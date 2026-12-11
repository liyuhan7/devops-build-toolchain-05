CC := gcc
CFLAGS := -Wall -Wextra -Iinclude

all: build/calc

build:
	mkdir -p build

build/main.o: src/main.c include/ops.h | build
	$(CC) $(CFLAGS) -c src/main.c -o build/main.o

build/math_ops.o: src/math_ops.c include/ops.h include/version.h | build
	$(CC) $(CFLAGS) -c src/math_ops.c -o build/math_ops.o

build/format.o: src/format.c include/ops.h | build
	$(CC) $(CFLAGS) -c src/format.c -o build/format.o

build/calc: build/main.o build/math_ops.o build/format.o
	$(CC) $(CFLAGS) $^ -o $@

check: build/calc
	./build/calc | grep -qx 23

clean:
	rm -rf build

.PHONY: all check clean
