#include <stdio.h>
#include <string.h>
#include "config.h"
#include "extra.h"

int helper(void);

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "--version") == 0) {
        printf("%s-%d\n", B_CHECK_LABEL, VALUE + helper());
        return 0;
    }
    printf("%d\n", VALUE + helper());
    return 0;
}
