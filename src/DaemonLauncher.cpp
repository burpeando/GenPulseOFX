// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "DaemonLauncher.h"
#include "StatusMessages.h"

#include "ConfigFile.h"
#include "Constants.h"
#include "Json.h"

#include <atomic>
#include <cwctype>
#include <filesystem>
#include <fstream>
#include <thread>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

namespace genpulse {

namespace {

#ifdef _WIN32

constexpr DWORD kLaunchWaitMs = 45000;
constexpr DWORD kReadyWaitMs = 30000;

std::wstring envVar(const wchar_t* name) {
    DWORD n = GetEnvironmentVariableW(name, nullptr, 0);
    if (n == 0) return {};
    std::wstring value(n, L'\0');
    DWORD got = GetEnvironmentVariableW(name, value.data(), n);
    if (got == 0 || got >= n) return {};
    value.resize(got);
    return value;
}

std::wstring widen(const std::string& text) {
    if (text.empty()) return {};
    int n = MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    if (n <= 0) return {};
    std::wstring wide(static_cast<size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), wide.data(), n);
    return wide;
}

std::string narrow(const std::wstring& text) {
    if (text.empty()) return {};
    int n = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
    if (n <= 0) return {};
    std::string out(static_cast<size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), n, nullptr, nullptr);
    return out;
}

std::wstring trim(std::wstring text) {
    while (!text.empty() && iswspace(text.front())) text.erase(text.begin());
    while (!text.empty() && iswspace(text.back())) text.pop_back();
    return text;
}

std::filesystem::path appDataDir() {
    if (std::wstring local = envVar(L"LOCALAPPDATA"); !local.empty())
        return std::filesystem::path(local) / L"GenPulse";
    if (std::wstring temp = envVar(L"TEMP"); !temp.empty())
        return std::filesystem::path(temp) / L"GenPulse";
    return std::filesystem::path(L".") / L"GenPulse";
}

std::filesystem::path daemonLog() {
    return appDataDir() / L"logs" / L"daemon.log";
}

std::string winMessage(DWORD code) {
    wchar_t* buf = nullptr;
    DWORD n = FormatMessageW(
        FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
        nullptr, code, 0, reinterpret_cast<LPWSTR>(&buf), 0, nullptr);
    std::string msg = "Windows error " + std::to_string(code);
    if (n && buf) {
        std::wstring text(buf, n);
        while (!text.empty() && (text.back() == L'\r' || text.back() == L'\n' || text.back() == L' '))
            text.pop_back();
        msg = narrow(text);
    }
    if (buf) LocalFree(buf);
    return msg;
}

std::string logTail(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) return {};
    in.seekg(0, std::ios::end);
    const auto end = in.tellg();
    if (end <= 0) return {};
    const std::streamoff keep = 800;
    in.seekg(end > keep ? -keep : 0, end > keep ? std::ios::end : std::ios::beg);
    std::string data((std::istreambuf_iterator<char>(in)), {});
    std::string last;
    std::string cur;
    for (char c : data) {
        if (c == '\n' || c == '\r') {
            if (!cur.empty()) last = cur;
            cur.clear();
        } else {
            cur.push_back(c);
        }
    }
    if (!cur.empty()) last = cur;
    if (last.size() > 240) last.erase(0, last.size() - 240);
    return last;
}

bool readText(const std::filesystem::path& path, std::string& text, std::string& error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        error = status_text::readFileFailed.key + narrow(path.wstring());
        return false;
    }
    text.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
    if (text.size() >= 3 &&
        static_cast<unsigned char>(text[0]) == 0xEF &&
        static_cast<unsigned char>(text[1]) == 0xBB &&
        static_cast<unsigned char>(text[2]) == 0xBF) {
        text.erase(0, 3);
    }
    if (text.size() > (1u << 20)) {
        error = status_text::fileTooLarge.key + narrow(path.wstring());
        return false;
    }
    return true;
}

bool looksLikePath(const std::wstring& value) {
    return value.find(L'\\') != std::wstring::npos ||
           value.find(L'/') != std::wstring::npos ||
           value.find(L':') != std::wstring::npos;
}

// CommandLineToArgvW quoting.
std::wstring quoteArg(const std::wstring& arg) {
    if (arg.empty()) return L"\"\"";
    if (arg.find_first_of(L" \t\"") == std::wstring::npos) return arg;
    std::wstring out = L"\"";
    int backslashes = 0;
    for (wchar_t c : arg) {
        if (c == L'\\') {
            ++backslashes;
            continue;
        }
        if (c == L'"') {
            out.append(static_cast<size_t>(backslashes * 2 + 1), L'\\');
            out.push_back(L'"');
            backslashes = 0;
            continue;
        }
        if (backslashes) out.append(static_cast<size_t>(backslashes), L'\\');
        backslashes = 0;
        out.push_back(c);
    }
    if (backslashes) out.append(static_cast<size_t>(backslashes * 2), L'\\');
    out.push_back(L'"');
    return out;
}

struct LaunchPaths {
    std::wstring python;
    std::wstring src;
};

bool isBridgeRoot(const std::filesystem::path& root) {
    std::error_code ec;
    return std::filesystem::is_regular_file(root / L"daemon" / L"__main__.py", ec);
}

bool pythonExists(const std::wstring& path) {
    if (path.empty()) return false;
    if (!looksLikePath(path)) return true;
    std::error_code ec;
    return std::filesystem::is_regular_file(path, ec);
}

bool loadLaunchPaths(LaunchPaths& out, std::string& error) {
    out.python = trim(envVar(L"GENPULSE_DAEMON_PYTHON"));
    out.src = trim(envVar(L"GENPULSE_DAEMON_SRC"));
    std::wstring comfyPython;
    std::wstring comfyDir;
    const auto file = bridgeConfigFile();
    std::error_code ec;
    if (std::filesystem::is_regular_file(file, ec)) {
        std::string text;
        if (!readText(file, text, error)) return false;
        if (out.python.empty()) out.python = trim(widen(jsonGetString(text, "daemon_python")));
        if (out.src.empty()) out.src = trim(widen(jsonGetString(text, "daemon_src")));
        comfyPython = trim(widen(jsonGetString(text, "comfy_python")));
        comfyDir = trim(widen(jsonGetString(text, "comfy_dir")));
    }
    if (!isBridgeRoot(out.src)) out.src = bundledBridgeRoot().wstring();
    if (!isBridgeRoot(out.src)) {
        error = status_text::bridgeFilesMissing.key;
        return false;
    }
    if (!pythonExists(out.python)) out.python = comfyPython;
    if (!pythonExists(out.python)) out.python = detectComfyPython(comfyDir);
    if (!pythonExists(out.python)) {
        error = status_text::comfyFolderUnset.key;
        return false;
    }
    return true;
}

bool pipeIsReady() {
    if (WaitNamedPipeW(kDaemonPipeName, 50)) return true;
    // A busy pipe is a live daemon; a missing pipe is not.
    return GetLastError() == ERROR_SEM_TIMEOUT;
}

struct HeldMutex {
    HANDLE handle = nullptr;
    bool owns = false;
    ~HeldMutex() {
        if (owns) ReleaseMutex(handle);
        if (handle) CloseHandle(handle);
    }
};

bool lockLaunch(HeldMutex& held, std::string& error) {
    SetLastError(0);
    held.handle = CreateMutexW(nullptr, FALSE, L"Local\\GenPulseDaemonLaunch");
    if (!held.handle) {
        error = status_text::daemonStartLockFailed.key + winMessage(GetLastError());
        return false;
    }
    const DWORD wait = WaitForSingleObject(held.handle, kLaunchWaitMs);
    if (wait != WAIT_OBJECT_0 && wait != WAIT_ABANDONED) {
        error = status_text::daemonStartLockTimeout.key;
        return false;
    }
    held.owns = true;
    return true;
}

struct Spawned {
    PROCESS_INFORMATION pi{};
    ~Spawned() {
        if (pi.hThread) CloseHandle(pi.hThread);
        if (pi.hProcess) CloseHandle(pi.hProcess);
    }
};

constexpr DWORD kUnicodeEnv = 0x00000400; // CREATE_UNICODE_ENVIRONMENT

// Natron (or a Python already on PATH) often exports PYTHONHOME / PYTHONPATH.
// A 3.10 ComfyUI then loads another version's stdlib and dies with
// ZipImportError: bad magic number in 'encodings'.
std::wstring cleanPythonEnvironment() {
    wchar_t* block = GetEnvironmentStringsW();
    if (!block) return {};
    std::wstring out;
    for (const wchar_t* entry = block; *entry; ) {
        const std::wstring line = entry;
        entry += line.size() + 1;
        const auto eq = line.find(L'=');
        std::wstring key = eq == std::wstring::npos ? line : line.substr(0, eq);
        for (wchar_t& c : key) c = static_cast<wchar_t>(towupper(c));
        if (key == L"PYTHONHOME" || key == L"PYTHONPATH" || key == L"PYTHONSTARTUP" ||
            key == L"PYTHONUTF8" || key == L"PYTHONIOENCODING")
            continue;
        out += line;
        out.push_back(L'\0');
    }
    FreeEnvironmentStringsW(block);
    // Stdout is a log file, not a console. Without this, Python uses cp1252 and a
    // custom node that prints an emoji aborts ComfyUI.
    out += L"PYTHONUTF8=1";
    out.push_back(L'\0');
    out += L"PYTHONIOENCODING=utf-8";
    out.push_back(L'\0');
    out.push_back(L'\0');
    return out;
}

std::wstring pythonWorkDir(const std::wstring& python) {
    if (!looksLikePath(python)) return {};
    return std::filesystem::path(python).parent_path().wstring();
}

// -m daemon only works when the bridge root is the current directory. The
// current directory has to be the Python folder so Windows loads that
// install's DLL, so the bridge root is inserted on sys.path instead.
std::wstring daemonLaunchArgs(const std::wstring& bridgeRoot) {
    std::wstring escaped;
    for (wchar_t c : bridgeRoot) {
        if (c == L'\\') escaped += L"\\\\";
        else escaped.push_back(c);
    }
    return L"-u -c \"import sys,runpy; sys.path.insert(0, \\\"" + escaped +
           L"\\\"); runpy.run_module('daemon', run_name='__main__')\"";
}

bool spawnDaemon(const LaunchPaths& paths, Spawned& spawned, std::string& error) {
    std::error_code ec;
    std::filesystem::create_directories(daemonLog().parent_path(), ec);

    SECURITY_ATTRIBUTES inherit{};
    inherit.nLength = sizeof inherit;
    inherit.bInheritHandle = TRUE;

    HANDLE log = CreateFileW(daemonLog().c_str(), FILE_APPEND_DATA,
                             FILE_SHARE_READ | FILE_SHARE_WRITE, &inherit, OPEN_ALWAYS,
                             FILE_ATTRIBUTE_NORMAL, nullptr);
    if (log == INVALID_HANDLE_VALUE) {
        error = status_text::openFileFailed.key + narrow(daemonLog().wstring()) + ": " + winMessage(GetLastError());
        return false;
    }
    HANDLE nul = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             &inherit, OPEN_EXISTING, 0, nullptr);
    if (nul == INVALID_HANDLE_VALUE) {
        CloseHandle(log);
        error = status_text::openNullFailed.key + winMessage(GetLastError());
        return false;
    }

    const std::wstring header = L"\r\n--- starting " + paths.python + L" " + daemonLaunchArgs(paths.src) + L"\r\n";
    std::string headerUtf8 = narrow(header);
    DWORD written = 0;
    WriteFile(log, headerUtf8.data(), static_cast<DWORD>(headerUtf8.size()), &written, nullptr);

    const bool explicitPath = looksLikePath(paths.python);
    const std::wstring command = quoteArg(paths.python) + L" " + daemonLaunchArgs(paths.src);
    const std::wstring workDir = pythonWorkDir(paths.python);
    std::wstring environment = cleanPythonEnvironment();
    HANDLE inherited[2] = {nul, log};

    SIZE_T attrSize = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &attrSize);
    auto list = static_cast<PPROC_THREAD_ATTRIBUTE_LIST>(
        attrSize ? HeapAlloc(GetProcessHeap(), 0, attrSize) : nullptr);
    const bool initialized = list && InitializeProcThreadAttributeList(list, 1, 0, &attrSize);
    const bool listed = initialized &&
                        UpdateProcThreadAttribute(list, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                                  inherited, sizeof inherited, nullptr, nullptr);

    STARTUPINFOEXW info{};
    info.StartupInfo.cb = listed ? sizeof info : sizeof(STARTUPINFOW);
    info.StartupInfo.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    info.StartupInfo.wShowWindow = SW_HIDE;
    info.StartupInfo.hStdInput = nul;
    info.StartupInfo.hStdOutput = log;
    info.StartupInfo.hStdError = log;
    if (listed) info.lpAttributeList = list;

    const DWORD flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | kUnicodeEnv |
                        (listed ? EXTENDED_STARTUPINFO_PRESENT : 0);

    auto tryCreate = [&](DWORD createFlags) {
        if (spawned.pi.hThread) CloseHandle(spawned.pi.hThread);
        if (spawned.pi.hProcess) CloseHandle(spawned.pi.hProcess);
        spawned.pi = {};
        std::vector<wchar_t> buffer(command.begin(), command.end());
        buffer.push_back(L'\0');
        return CreateProcessW(
                   explicitPath ? paths.python.c_str() : nullptr,
                   buffer.data(),
                   nullptr, nullptr, TRUE, createFlags,
                   environment.empty() ? nullptr : environment.data(),
                   workDir.empty() ? nullptr : workDir.c_str(),
                   &info.StartupInfo, &spawned.pi) == TRUE;
    };

    DWORD createError = ERROR_SUCCESS;
    bool ok = tryCreate(flags | CREATE_BREAKAWAY_FROM_JOB);
    if (!ok) {
        createError = GetLastError();
        ok = tryCreate(flags);
        if (!ok) createError = GetLastError();
    }

    if (initialized) DeleteProcThreadAttributeList(list);
    if (list) HeapFree(GetProcessHeap(), 0, list);
    CloseHandle(log);
    CloseHandle(nul);

    if (!ok) {
        error = status_text::daemonStartFailed.key + winMessage(createError) +
                ". See " + narrow(daemonLog().wstring());
        return false;
    }
    return true;
}

// Returns false only when the process could not be started or did not finish in time.
bool runPython(const std::wstring& python, const std::wstring& arguments, DWORD timeoutMs,
               DWORD& exitCode, std::string& error) {
    std::error_code ec;
    std::filesystem::create_directories(daemonLog().parent_path(), ec);
    const auto logPath = daemonLog().parent_path() / L"python-setup.log";

    SECURITY_ATTRIBUTES inherit{};
    inherit.nLength = sizeof inherit;
    inherit.bInheritHandle = TRUE;
    HANDLE log = CreateFileW(logPath.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             &inherit, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    HANDLE nul = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             &inherit, OPEN_EXISTING, 0, nullptr);
    if (log == INVALID_HANDLE_VALUE || nul == INVALID_HANDLE_VALUE) {
        if (log != INVALID_HANDLE_VALUE) CloseHandle(log);
        if (nul != INVALID_HANDLE_VALUE) CloseHandle(nul);
        error = status_text::writeFileFailed.key + narrow(logPath.wstring());
        return false;
    }
    const std::wstring header = L"\r\n--- " + python + L" " + arguments + L"\r\n";
    const std::string headerUtf8 = narrow(header);
    DWORD written = 0;
    WriteFile(log, headerUtf8.data(), static_cast<DWORD>(headerUtf8.size()), &written, nullptr);

    std::wstring command = quoteArg(python) + L" " + arguments;
    const std::wstring workDir = pythonWorkDir(python);
    std::wstring environment = cleanPythonEnvironment();
    STARTUPINFOW info{};
    info.cb = sizeof info;
    info.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    info.wShowWindow = SW_HIDE;
    info.hStdInput = nul;
    info.hStdOutput = log;
    info.hStdError = log;
    PROCESS_INFORMATION pi{};
    std::vector<wchar_t> buffer(command.begin(), command.end());
    buffer.push_back(L'\0');
    const bool explicitPath = looksLikePath(python);
    BOOL ok = CreateProcessW(explicitPath ? python.c_str() : nullptr, buffer.data(),
                             nullptr, nullptr, TRUE,
                             CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | kUnicodeEnv,
                             environment.empty() ? nullptr : environment.data(),
                             workDir.empty() ? nullptr : workDir.c_str(),
                             &info, &pi);
    CloseHandle(log);
    CloseHandle(nul);
    if (!ok) {
        error = status_text::runPythonFailed.key + narrow(python) + ": " + winMessage(GetLastError());
        return false;
    }
    const DWORD wait = WaitForSingleObject(pi.hProcess, timeoutMs);
    if (wait != WAIT_OBJECT_0) {
        TerminateProcess(pi.hProcess, 1);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        error = status_text::pythonTimeout.key + narrow(logPath.wstring());
        return false;
    }
    exitCode = 1;
    GetExitCodeProcess(pi.hProcess, &exitCode);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return true;
}

void reportProgress(const std::function<void(const std::string&)>& progress, const std::string& message) {
    if (progress) progress(message);
}

bool ensureBridgePackages(const std::wstring& python, std::string& error,
                          const std::function<void(const std::string&)>& progress) {
    DWORD code = 1;
    reportProgress(progress, status_text::checkingPythonPackages.key);
    if (!runPython(python, L"-c \"import requests, PIL\"", 20000, code, error)) return false;
    if (code == 0) return true;

    std::atomic<bool> finished{false};
    std::thread ticker;
    if (progress) {
        ticker = std::thread([&] {
            for (int seconds = 0; !finished.load(); ++seconds) {
                reportProgress(progress,
                    status_text::installingPythonPackages.key +
                    std::to_string(seconds) + "s)...");
                for (int slice = 0; slice < 10 && !finished.load(); ++slice) Sleep(100);
            }
        });
    }
    const bool ran = runPython(python,
                                L"-m pip install --disable-pip-version-check \"requests>=2.31.0\" \"pillow>=10.0.0\"",
                                180000, code, error);
    finished = true;
    if (ticker.joinable()) ticker.join();
    if (!ran) return false;
    const auto logPath = daemonLog().parent_path() / L"python-setup.log";
    if (code != 0) {
        const std::string tail = logTail(logPath);
        error = status_text::pythonPackagesMissing.key;
        if (!tail.empty()) error += " " + tail;
        return false;
    }
    if (!runPython(python, L"-c \"import requests, PIL\"", 20000, code, error)) return false;
    if (code != 0) {
        error = status_text::pythonPackagesUnavailable.key +
                narrow(logPath.wstring());
        return false;
    }
    return true;
}

#endif // _WIN32

} // namespace

#ifdef _WIN32

bool daemonIsRunning(bool& running, std::string& error) {
    running = false;
    SetLastError(0);
    HANDLE mutex = OpenMutexW(SYNCHRONIZE, FALSE, kDaemonMutexName);
    if (mutex) {
        CloseHandle(mutex);
        running = true;
        return true;
    }
    const DWORD code = GetLastError();
    // A daemon built before the mutex still owns the pipe. Treat that as running
    // so a click does not start a second process.
    if (pipeIsReady()) {
        running = true;
        return true;
    }
    if (code == ERROR_FILE_NOT_FOUND) return true;
    error = status_text::daemonCheckFailed.key + winMessage(code);
    return false;
}

bool startDaemon(std::string& error, const std::function<void(const std::string&)>& progress) {
    bool running = false;
    if (!daemonIsRunning(running, error)) return false;
    if (!running) {
        // The pipe disappears for a moment between requests. Look twice before spawning.
        Sleep(200);
        if (!daemonIsRunning(running, error)) return false;
    }
    if (running) {
        // The mutex is claimed before the pipe exists, and the pipe is absent
        // between requests. Wait until it accepts a connection.
        for (int i = 0; i < 50 && !pipeIsReady(); ++i) {
            bool still = false;
            std::string ignored;
            if (!daemonIsRunning(still, ignored) || !still) {
                running = false;
                break;
            }
            Sleep(20);
        }
        if (running) return true;
    }

    HeldMutex held;
    if (!lockLaunch(held, error)) return false;

    if (!daemonIsRunning(running, error)) return false;
    if (running) return true;

    reportProgress(progress, status_text::startingBridge.key);
    LaunchPaths paths;
    if (!loadLaunchPaths(paths, error)) return false;
    if (!ensureBridgePackages(paths.python, error, progress)) return false;

    reportProgress(progress, status_text::startingBridge.key);
    Spawned spawned;
    if (!spawnDaemon(paths, spawned, error)) return false;

    const int attempts = static_cast<int>(kReadyWaitMs / 200);
    for (int attempt = 0; attempt < attempts; ++attempt) {
        if (attempt % 5 == 0)
            reportProgress(progress, status_text::waitingBridge.key + std::to_string(attempt / 5) + "s)...");
        const DWORD wait = WaitForSingleObject(spawned.pi.hProcess, 200);
        if (pipeIsReady()) return true;
        if (wait == WAIT_OBJECT_0) {
            if (pipeIsReady()) return true;
            bool alive = false;
            if (daemonIsRunning(alive, error) && alive) return true;
            DWORD code = 0;
            GetExitCodeProcess(spawned.pi.hProcess, &code);
            const std::string tail = logTail(daemonLog());
            error = status_text::daemonExited.key + std::to_string(code) + ").";
            if (!tail.empty()) error += " " + tail;
            error += " See " + narrow(daemonLog().wstring());
            return false;
        }
    }
    error = status_text::daemonPipeMissing.key + narrow(daemonLog().wstring());
    return false;
}

#else

bool daemonIsRunning(bool& running, std::string& error) {
    running = false;
    error = status_text::daemonLaunchUnsupported.key;
    return false;
}

bool startDaemon(std::string& error, const std::function<void(const std::string&)>&) {
    error = status_text::daemonLaunchUnsupported.key;
    return false;
}

#endif

} // namespace genpulse
