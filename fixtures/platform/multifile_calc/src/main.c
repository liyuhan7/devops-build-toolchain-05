#include <stdio.h>
#include "ops.h"

int main(void) {
    int sum = calc_add(2, 3);
    int prod = calc_mul(3, 4);
    int summary = format_summary(sum + prod);
    if (summary != 23) {
        fprintf(stderr, "unexpected summary: %d\n", summary);
        return 1;
    }
    printf("%d\n", summary);
    return 0;
}
