// Standalone injected host: verifies resolution and disabled-mode forwarding with
// fake original functions. Never moves/hides the user's cursor or switches focus.
#include <dlfcn.h>
#include <stdio.h>

int main(void) {
    int (*test)(void) = (int (*)(void))dlsym(RTLD_DEFAULT, "cd_mouse_guard_test");
    if (!test || !test()) { fprintf(stderr, "mouse guard test FAILED\n"); return 1; }
    puts("mouse guard alias resolution and disabled forwarding PASS");
    return 0;
}
