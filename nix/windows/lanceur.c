/* Banquise.exe : prépare les chemins du dossier portable, puis lance l'application.
   Avec LIGHT, il cherche d'abord le Python de l'ordinateur. */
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

#define ECHEC L"Banquise n'a pas pu démarrer.\n\nLe détail se trouve dans donnees\\erreurs.txt."

static void dire(const wchar_t *texte) { MessageBoxW(NULL, texte, L"Banquise", MB_ICONERROR); }

/* Rend -1 si le programme ne se lance pas, 0 s'il tourne encore après quelques secondes, sinon son code de sortie. */
static int lancer(const wchar_t *programme, const wchar_t *quoi) {
    _snwprintf(commande, LONG_MAX_CHEMIN - 1, L"\"%ls\" -P %ls%ls", programme, quoi, arguments());
    STARTUPINFOW s = {.cb = sizeof s};
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(programme, commande, NULL, NULL, FALSE, 0, NULL, NULL, &s, &pi)) return -1;
    DWORD code = 0;
    if (WaitForSingleObject(pi.hProcess, 30000) != WAIT_OBJECT_0 || !GetExitCodeProcess(pi.hProcess, &code)) code = 0;
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return (int)code;
}

#ifdef LIGHT
/* Les Python installés s'inscrivent dans le registre (PEP 514). demarrer.py dit si chacun convient, par son code de sortie. */
enum { SANS_POLARS = 10, VIEUX_POLARS = 11, MAUVAIS_PYTHON = 12 };

static const wchar_t *VERSIONS[] = {L"3.14", L"3.15", L"3.13", L"3.12"};
static wchar_t essayes[16][MAX_PATH], retenu[MAX_PATH], message[4096];
static int nb_essayes, raison;

/* Vrai si la recherche est finie : l'application tourne, ou elle a échoué pour une raison que changer de Python ne règle pas. */
static int essayer(const wchar_t *pythonw, int *code) {
    if (GetFileAttributesW(pythonw) == INVALID_FILE_ATTRIBUTES || wcslen(pythonw) >= MAX_PATH || nb_essayes == 16) return 0;
    for (int i = 0; i < nb_essayes; i++)
        if (!_wcsicmp(essayes[i], pythonw)) return 0;
    wcscpy(essayes[nb_essayes++], pythonw);
    static wchar_t quoi[LONG_MAX_CHEMIN];
    _snwprintf(quoi, LONG_MAX_CHEMIN - 1, L"\"%ls\\application\\demarrer.py\"", dossier);
    *code = lancer(pythonw, quoi);
    if (*code == SANS_POLARS || *code == VIEUX_POLARS) {
        if (raison != SANS_POLARS && raison != VIEUX_POLARS) {
            raison = *code;
            wcscpy(retenu, pythonw);
        }
        return 0;
    }
    if (*code == MAUVAIS_PYTHON || *code < 0) {
        if (!raison) raison = MAUVAIS_PYTHON;
        return 0;
    }
    return 1;
}

static int essayer_registre(HKEY racine, const wchar_t *version, int *code) {
    HKEY cle;
    if (RegOpenKeyExW(racine, L"Software\\Python\\PythonCore", 0, KEY_READ | KEY_WOW64_64KEY, &cle)) return 0;
    wchar_t nom[128], chemin[MAX_PATH], sous[192];
    int fini = 0;
    for (DWORD i = 0;; i++) {
        DWORD n = 128;
        if (RegEnumKeyExW(cle, i, nom, &n, NULL, NULL, NULL, NULL)) break;
        if (wcsncmp(nom, version, wcslen(version))) continue;
        _snwprintf(sous, 191, L"%ls\\InstallPath", nom);
        DWORD taille = sizeof chemin;
        if (RegGetValueW(cle, sous, L"WindowedExecutablePath", RRF_RT_REG_SZ, NULL, chemin, &taille)) {
            taille = sizeof chemin - 32 * sizeof(wchar_t);
            if (RegGetValueW(cle, sous, NULL, RRF_RT_REG_SZ, NULL, chemin, &taille)) continue;
            size_t l = wcslen(chemin);
            wcscat(chemin, l && chemin[l - 1] == L'\\' ? L"pythonw.exe" : L"\\pythonw.exe");
        }
        if ((fini = essayer(chemin, code))) break;
    }
    RegCloseKey(cle);
    return fini;
}

static int trouver(int *code) {
    wchar_t chemin[MAX_PATH], *fin;
    /* python.txt, à côté du programme : le chemin d'un python.exe choisi par l'utilisateur. */
    _snwprintf(valeur, LONG_MAX_CHEMIN * 2 - 1, L"%ls\\python.txt", dossier);
    HANDLE f = CreateFileW(valeur, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (f != INVALID_HANDLE_VALUE) {
        char octets[MAX_PATH * 3] = "";
        DWORD lus = 0;
        ReadFile(f, octets, sizeof octets - 1, &lus, NULL);
        CloseHandle(f);
        char *debut = strncmp(octets, "\xef\xbb\xbf", 3) ? octets : octets + 3;
        debut += strspn(debut, " \t\"");
        debut[strcspn(debut, "\r\n\"")] = 0;
        if (MultiByteToWideChar(CP_UTF8, 0, debut, -1, chemin, MAX_PATH) && *chemin) {
            fin = wcsrchr(chemin, L'\\');
            if (fin && !_wcsicmp(fin, L"\\python.exe") && wcslen(chemin) < MAX_PATH - 1) wcscpy(fin, L"\\pythonw.exe");
            if (GetFileAttributesW(chemin) == INVALID_FILE_ATTRIBUTES) {
                _snwprintf(message, 4095, L"Le Python indiqué dans python.txt est introuvable :\n\n%ls\n\nCorrigez ce chemin, ou supprimez python.txt.", chemin);
                dire(message);
                *code = 0;
                return 1;
            }
            if (essayer(chemin, code)) return 1;
            if (raison) return 0; /* ce choix est explicite : ne pas en prendre un autre sans le dire */
        }
    }
    for (size_t i = 0; i < sizeof VERSIONS / sizeof *VERSIONS; i++) {
        if (essayer_registre(HKEY_CURRENT_USER, VERSIONS[i], code) || essayer_registre(HKEY_LOCAL_MACHINE, VERSIONS[i], code)) return 1;
        wchar_t local[MAX_PATH / 2];
        DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", local, MAX_PATH / 2);
        if (n && n < MAX_PATH / 2) {
            _snwprintf(chemin, MAX_PATH - 1, L"%ls\\Python\\pythoncore-%ls-64\\pythonw.exe", local, VERSIONS[i]);
            if (essayer(chemin, code)) return 1;
        }
    }
    DWORD n = SearchPathW(ancien, L"pythonw.exe", NULL, MAX_PATH, chemin, NULL);
    return n && n < MAX_PATH && essayer(chemin, code);
}

static int chercher_python(void) {
    int code = 0;
    if (trouver(&code)) {
        if (code) dire(ECHEC);
        return code;
    }
    if (raison == SANS_POLARS || raison == VIEUX_POLARS) {
        wchar_t *fin = wcsrchr(retenu, L'\\');
        if (fin && !_wcsicmp(fin, L"\\pythonw.exe")) wcscpy(fin, L"\\python.exe");
        _snwprintf(message, 4095,
                   L"%ls\n\nOuvrez l'Invite de commandes et lancez :\n\n\"%ls\" -m pip install --upgrade \"polars>=2.2\"\n\nPuis relancez Banquise. Ctrl+C copie ce message.",
                   raison == SANS_POLARS ? L"Python est bien installé, mais il lui manque Polars." : L"Le Polars installé est trop ancien : il faut la version 2.2 ou plus récente.", retenu);
        dire(message);
    } else {
        _snwprintf(message, 4095,
                   L"%ls\n\n1. Installez Python 3.14 (64 bits) depuis python.org.\n2. Ouvrez l'Invite de commandes et lancez :\n\npy -3.14 -m pip install \"polars>=2.2\"\n\nPuis relancez Banquise. Le fichier LISEZMOI.txt donne plus de détails.",
                   raison ? L"Le Python installé ne convient pas : il faut une version 3.12 à 3.15, en 64 bits (x64)." : L"Python est introuvable sur cet ordinateur.");
        dire(message);
    }
    return 1;
}
#endif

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
#ifdef LIGHT
    return chercher_python();
#else
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    static wchar_t programme[LONG_MAX_CHEMIN];
    _snwprintf(programme, LONG_MAX_CHEMIN - 1, L"%ls\\application\\banquise.exe", dossier);
    int code = lancer(programme, L"-m banquise");
    if (code < 0)
        dire(L"Le dossier « application » est introuvable ou bloqué.\n\nDécompressez toute l'archive, puis lancez Banquise.exe depuis le dossier obtenu.");
    else if (code)
        dire(ECHEC);
    return code;
#endif
}
