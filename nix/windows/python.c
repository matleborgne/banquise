/* application\banquise.exe : pythonw.exe sous un autre nom, avec l'icône et le manifeste de l'application.
   Le manifeste compte : il fait lire en UTF-8 les chemins accentués, comme C:\Users\Hélène. */
#include <windows.h>

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR a, int montrer) {
    (void)h; (void)p; (void)a; (void)montrer;
    int n;
    wchar_t **arguments = CommandLineToArgvW(GetCommandLineW(), &n);
    HMODULE python = LoadLibraryW(L"python314.dll");
    int (*lancer)(int, wchar_t **) = python ? (int (*)(int, wchar_t **))(void *)GetProcAddress(python, "Py_Main") : NULL;
    return lancer ? lancer(n, arguments) : 1;
}
