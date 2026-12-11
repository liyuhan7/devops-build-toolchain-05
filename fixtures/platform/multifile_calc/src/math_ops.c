#include "ops.h"
#include "version.h"

int calc_add(int a, int b) {
    return (a + b) * CALC_FACTOR;
}

int calc_mul(int a, int b) {
    return a * b;
}
