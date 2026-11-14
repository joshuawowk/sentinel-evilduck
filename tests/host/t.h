/* Minimal test helpers: CHECK prints the failing expression and counts it. */
#pragma once
#include <stdio.h>
static int t_fail, t_run;
#define CHECK(x) do { t_run++; if (!(x)) { t_fail++; printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #x); } } while (0)
#define DONE() (printf("%d checks, %d failed\n", t_run, t_fail), t_fail ? 1 : 0)
