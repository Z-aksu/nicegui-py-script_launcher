#ifndef WORKBENCH_AUTH_STATUS_H
#define WORKBENCH_AUTH_STATUS_H

#include <stddef.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

/* Only lifecycle notifications use this socket. The password goes to sudo's
 * anonymous askpass pipe, which the workbench does not inherit. */
static int send_status(const char *path, char event)
{
    struct sockaddr_un address = {0};
    if (path == NULL || strlen(path) >= sizeof(address.sun_path))
        return -1;

    address.sun_family = AF_UNIX;
    strcpy(address.sun_path, path);
    socklen_t length = offsetof(struct sockaddr_un, sun_path) + strlen(path) + 1;
#ifdef __APPLE__
    address.sun_len = length;
#endif
    int fd = socket(AF_UNIX, SOCK_DGRAM, 0);
    if (fd < 0)
        return -1;
    ssize_t sent = sendto(fd, &event, 1, MSG_DONTWAIT, (struct sockaddr *)&address, length);
    close(fd);
    return sent == 1 ? 0 : -1;
}

#endif
