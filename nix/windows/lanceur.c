/* Banquise.exe : prépare les chemins du dossier portable, puis lance application\banquise.exe. */
#include <windows.h>
#include <wchar.h>

#define LONG_MAX_CHEMIN 32768

static wchar_t dossier[LONG_MAX_CHEMIN], valeur[LONG_MAX_CHEMIN * 2], ancien[LONG_MAX_CHEMIN], commande[LONG_MAX_CHEMIN];

static void variable(const wchar_t *nom, const wchar_t *suite) {
    _snwprintf(valeur, LONG_MAX_CHEMIN * 2 - 1, L"%ls%ls", dossier, suite);
    SetEnvironmentVariableW(nom, valeur);
}

/* Les réglages et les copies restent dans le dossier, s'il accepte l'écriture. */
static int donnees_ici(void) {
    _snwprintf(valeur, LONG_MAX_CHEMIN * 2 - 1, L"%ls\\donnees", dossier);
    CreateDirectoryW(valeur, NULL);
    wcscat(valeur, L"\\essai.tmp");
    HANDLE f = CreateFileW(valeur, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_FLAG_DELETE_ON_CLOSE, NULL);
    if (f == INVALID_HANDLE_VALUE) return 0;
    CloseHandle(f);
    return 1;
}

/* Les arguments de l'utilisateur, tels quels, après le nom du programme. */
static const wchar_t *arguments(void) {
    const wchar_t *c = GetCommandLineW();
    int guillemets = 0;
    for (; *c && (guillemets || (*c != L' ' && *c != L'\t')); c++)
        if (*c == L'"') guillemets = !guillemets;
    return c;
}

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR a, int montrer) {
    (void)h; (void)p; (void)a; (void)montrer;
    GetModuleFileNameW(NULL, dossier, LONG_MAX_CHEMIN - 1);
    wchar_t *fin = wcsrchr(dossier, L'\\');
    if (fin) *fin = 0;

    if (donnees_ici()) {
        variable(L"XDG_CONFIG_HOME", L"\\donnees");
        variable(L"XDG_CACHE_HOME", L"\\donnees\\cache");
    } else {
        wchar_t local[LONG_MAX_CHEMIN / 4];
        if (GetEnvironmentVariableW(L"LOCALAPPDATA", local, LONG_MAX_CHEMIN / 4)) {
            SetEnvironmentVariableW(L"XDG_CONFIG_HOME", local);
            wcscat(local, L"\\banquise-cache");
            SetEnvironmentVariableW(L"XDG_CACHE_HOME", local);
        }
    }

    ancien[0] = 0;
    GetEnvironmentVariableW(L"PATH", ancien, LONG_MAX_CHEMIN - 1);
    _snwprintf(valeur, LONG_MAX_CHEMIN * 2 - 1, L"%ls\\application;%ls\\application\\Library\\bin;%ls", dossier, dossier, ancien);
    SetEnvironmentVariableW(L"PATH", valeur);
    /* Un autre Python ou un autre GTK installé ne doit rien changer ici. */
    const wchar_t *oublier[] = {L"PYTHONHOME", L"PYTHONPATH", L"PYTHONSTARTUP", L"GI_TYPELIB_PATH", L"GTK_PATH", L"GTK_EXE_PREFIX",
                                L"GTK_DATA_PREFIX", L"GTK_THEME", L"XDG_DATA_DIRS", L"GDK_PIXBUF_MODULE_FILE", L"GSETTINGS_SCHEMA_DIR"};
    for (size_t i = 0; i < sizeof oublier / sizeof *oublier; i++) SetEnvironmentVariableW(oublier[i], NULL);
    /* Les textes sont dessinés comme sous Linux, avec les polices du dossier. */
    SetEnvironmentVariableW(L"PANGOCAIRO_BACKEND", L"fc");
    variable(L"FONTCONFIG_FILE", L"\\application\\fonts.conf");
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");

    static wchar_t programme[LONG_MAX_CHEMIN];
    _snwprintf(programme, LONG_MAX_CHEMIN - 1, L"%ls\\application\\banquise.exe", dossier);
    _snwprintf(commande, LONG_MAX_CHEMIN - 1, L"\"%ls\" -P -m banquise%ls", programme, arguments());

    STARTUPINFOW s = {.cb = sizeof s};
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(programme, commande, NULL, NULL, FALSE, 0, NULL, NULL, &s, &pi)) {
        MessageBoxW(NULL, L"Le dossier « application » est introuvable ou bloqué.\n\nDécompressez toute l'archive, puis lancez Banquise.exe depuis le dossier obtenu.", L"Banquise", MB_ICONERROR);
        return 1;
    }
    /* Une fermeture dans les premières secondes, avec une erreur, doit se voir. */
    DWORD code = 0;
    if (WaitForSingleObject(pi.hProcess, 15000) == WAIT_OBJECT_0 && GetExitCodeProcess(pi.hProcess, &code) && code)
        MessageBoxW(NULL, L"Banquise n'a pas pu démarrer.\n\nLe détail se trouve dans donnees\\erreurs.txt.", L"Banquise", MB_ICONERROR);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return (int)code;
}
