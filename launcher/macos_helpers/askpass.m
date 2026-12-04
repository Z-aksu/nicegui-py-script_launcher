#import <AppKit/AppKit.h>

#include "auth_status.h"
#include <stdio.h>
#include <stdlib.h>

int main(int argc, const char **argv)
{
    @autoreleasepool {
        NSString *address = NSProcessInfo.processInfo.environment[@"WORKBENCH_AUTH_STATUS"];
        if (address == nil || send_status(address.fileSystemRepresentation, 'W') < 0)
            return EXIT_FAILURE;

        NSDictionary<NSString *, NSString *> *env = NSProcessInfo.processInfo.environment;
        NSApplication *application = NSApplication.sharedApplication;
        [application setActivationPolicy:NSApplicationActivationPolicyAccessory];

        NSAlert *alert = [[NSAlert alloc] init];
        alert.messageText = @"脚本工作台需要管理员授权";
        NSString *prompt = argc > 1 ? [NSString stringWithUTF8String:argv[1]] : nil;
        alert.informativeText = [NSString stringWithFormat:
            @"脚本：%@\n命令：%@\n工作目录：%@\n\n%@",
            env[@"WORKBENCH_AUTH_NAME"] ?: @"",
            env[@"WORKBENCH_AUTH_COMMAND"] ?: @"",
            env[@"WORKBENCH_AUTH_DIRECTORY"] ?: @"",
            prompt ?: @"请输入 macOS 登录密码"];
        [alert addButtonWithTitle:@"授权并运行"];
        [alert addButtonWithTitle:@"取消"].keyEquivalent = @"\033";

        NSSecureTextField *password = [[NSSecureTextField alloc] initWithFrame:NSMakeRect(0, 0, 280, 26)];
        password.placeholderString = @"密码";
        [password setAccessibilityLabel:@"管理员密码"];
        alert.accessoryView = password;
        alert.window.initialFirstResponder = password;

        // If the workbench disappears, close the prompt even while sudo waits for input.
        NSTimer *keepAlive = [NSTimer timerWithTimeInterval:1 repeats:YES block:^(NSTimer *timer) {
            if (send_status(address.fileSystemRepresentation, 'W') < 0) {
                [timer invalidate];
                [application abortModal];
            }
        }];
        [NSRunLoop.currentRunLoop addTimer:keepAlive forMode:NSModalPanelRunLoopMode];
#if __MAC_OS_X_VERSION_MAX_ALLOWED >= 140000
        if (@available(macOS 14.0, *)) {
            [application activate];
        } else
#endif
        {
            [application activateIgnoringOtherApps:YES];
        }
        [alert.window orderFrontRegardless];
        [alert.window makeFirstResponder:password];
        NSModalResponse response = [alert runModal];
        [keepAlive invalidate];

        if (response != NSAlertFirstButtonReturn) {
            password.stringValue = @"";
            send_status(address.fileSystemRepresentation, 'C');
            return EXIT_FAILURE;
        }

        NSString *answer = password.stringValue;
        password.stringValue = @"";
        if ([answer rangeOfCharacterFromSet:NSCharacterSet.newlineCharacterSet].location != NSNotFound)
            return EXIT_FAILURE;
        if (send_status(address.fileSystemRepresentation, 'V') < 0)
            return EXIT_FAILURE;

        // Stdout is consumed solely by sudo. Never send the answer to the status socket.
        return fputs(answer.UTF8String, stdout) == EOF || fputc('\n', stdout) == EOF
            || fflush(stdout) == EOF ? EXIT_FAILURE : EXIT_SUCCESS;
    }
}
