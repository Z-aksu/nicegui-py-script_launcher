#if !defined(__APPLE__)
#define _POSIX_C_SOURCE 200809L
#endif

#include "auth_status.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <sys/stat.h>
#include <sys/wait.h>

static volatile sig_atomic_t stopping;

static void request_stop(int sig)
{
    (void)sig;
    stopping = 1;
}

static int stop_requested(int timeout)
{
    struct pollfd control = {.fd = STDIN_FILENO, .events = POLLIN};
    if (stopping)
        return 1;
    int result = poll(&control, 1, timeout);
    return stopping || result > 0 || (result < 0 && errno != EINTR);
}

static void run_command(char **command)
{
    if (setpgid(0, 0) < 0) {
        perror("workbench setpgid");
        _exit(125);
    }

    int input = open("/dev/null", O_RDONLY);
    if (input < 0 || dup2(input, STDIN_FILENO) < 0) {
        perror("workbench /dev/null");
        _exit(125);
    }
    close(input);
    execv(command[0], command);
    perror(command[0]);
    _exit(127);
}

int main(int argc, char **argv)
{
    if (argc < 3 || argv[2][0] != '/')
        return 125;
    if (send_status(argv[1], 'R') < 0) {
        fputs("脚本工作台：无法连接管理员运行状态通道。\n", stderr);
        return 125;
    }

    struct stat input;
    if (fstat(STDIN_FILENO, &input) < 0 || !(S_ISFIFO(input.st_mode) || S_ISSOCK(input.st_mode))) {
        fputs("脚本工作台：sudo 未保留运行控制管道，命令没有启动。\n", stderr);
        return 125;
    }

    struct sigaction action = {.sa_handler = request_stop};
    sigemptyset(&action.sa_mask);
    sigaction(SIGTERM, &action, NULL);
    sigaction(SIGHUP, &action, NULL);
    sigaction(SIGINT, &action, NULL);
    if (stop_requested(0))
        return 143;

    pid_t child = fork();
    if (child < 0) {
        perror("workbench fork");
        return 125;
    }
    if (child == 0)
        run_command(argv + 2);

    // Both sides establish the group so Stop also works immediately after fork.
    if (setpgid(child, child) < 0 && errno != EACCES && errno != ESRCH) {
        perror("workbench setpgid");
        kill(child, SIGKILL);
    } else {
        for (;;) {
            siginfo_t child_status = {0};
            // Keep the leader unreaped until group cleanup, so its PID cannot be reused.
            if (waitid(P_PID, child, &child_status, WEXITED | WNOHANG | WNOWAIT) < 0 && errno != EINTR)
                break;
            if (child_status.si_pid == child || stop_requested(100))
                break;
        }
        kill(-child, SIGKILL);
    }

    int status;
    pid_t done;
    do {
        done = waitpid(child, &status, 0);
    } while (done < 0 && errno == EINTR);

    if (done < 0)
        return 125;
    if (WIFEXITED(status))
        return WEXITSTATUS(status);
    return WIFSIGNALED(status) ? 128 + WTERMSIG(status) : 125;
}
