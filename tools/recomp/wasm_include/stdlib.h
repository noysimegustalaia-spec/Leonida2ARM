#ifndef XR_WASM_STDLIB_H
#define XR_WASM_STDLIB_H
int rand(void);
void srand(unsigned);
int atoi(const char *);
double atof(const char *);
long strtol(const char *, char **, int);
#endif
