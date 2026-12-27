// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "SettingsDialog.h"

#include "ConfigFile.h"
#include "Json.h"
#include "NatronInsert.h"
#include "WindowIcon.h"
#include "WindowTheme.h"
#include "ofxsImageEffect.h"

#include <algorithm>
#include <cctype>
#include <filesystem>
#include <fstream>
#include <limits>
#include <string>
#include <utility>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <commctrl.h>
#include <shlobj.h>
#include <shobjidl.h>
#include <uxtheme.h>

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "shell32.lib")
#pragma comment(lib, "uuid.lib")
#pragma comment(lib, "comctl32.lib")

namespace genpulse {
namespace {

std::wstring currentHostName() {
    const OFX::ImageEffectHostDescription* host = OFX::getImageEffectHostDescription();
    std::string label = host && !host->hostLabel.empty() ? host->hostLabel : std::string();
    std::string folded = label;
    for (char& character : folded) {
        if (character >= 'A' && character <= 'Z')
            character = static_cast<char>(character - 'A' + 'a');
    }
    if (folded.find("nuke") != std::string::npos)
        return L"Nuke";
    if (folded.find("natron") != std::string::npos || label.empty())
        return L"Natron";
    return std::wstring(label.begin(), label.end());
}

std::wstring restartHostSentence(bool spanish) {
    const std::wstring host = currentHostName();
    if (spanish)
        return L"Guardado. Reinicia " + host + L" para aplicar el idioma.";
    return L"Saved. Restart " + host + L" to apply the language.";
}

std::wstring languageTip(bool spanish) {
    const std::wstring host = currentHostName();
    if (spanish)
        return L"Elige inglés o español; reinicia " + host + L" después de guardar.";
    return L"Choose English or Spanish; restart " + host + L" after saving.";
}


constexpr int kEditComfyDir = 1201;
constexpr int kEditComfyPython = 1202;
constexpr int kEditUrl = 1203;
constexpr int kEditExtra = 1204;
constexpr int kEditDaemonPython = 1205;
constexpr int kEditDaemonSrc = 1206;
constexpr int kEditResultsExport = 1207;
constexpr int kEditComfyOutputKeep = 1209;
constexpr int kEditNatronExe = 1210;
constexpr int kEditColorAliases = 1211;
constexpr int kEditComfyInputKeep = 1212;
constexpr int kEditSessionKeep = 1213;
constexpr int kLanguage = 1214;
constexpr int kBrowseComfyDir = 1301;
constexpr int kBrowseComfyPython = 1302;
constexpr int kBrowseDaemonPython = 1305;
constexpr int kBrowseDaemonSrc = 1306;
constexpr int kBrowseResultsExport = 1307;
constexpr int kBrowseNatronExe = 1308;

#ifndef EM_SETCUEBANNER
#define EM_SETCUEBANNER 0x1501
#endif

struct Form {
    std::wstring comfyDir;
    std::wstring comfyPython;
    std::wstring url;
    std::wstring extra;
    std::wstring daemonPython;
    std::wstring daemonSrc;
    std::wstring resultsExportDir;
    int comfyInputKeep = 25;
    int comfyOutputKeep = 25;
    int sessionKeep = 50;
    std::wstring natronExe;
    std::wstring colorAliases;
    std::string uploadFormat = "exr";
    std::string language = "en";
};

struct SettingsWindowData {
    WindowTheme theme;
    HWND tooltips = nullptr;
    int contentWidthPx = 0;
    int contentHeightPx = 0;
    int scrollX = 0;
    int scrollY = 0;
    int minTrackWidthPx = 0;
    int minTrackHeightPx = 0;
};

// Extra width on the right keeps controls clear of the vertical scrollbar.
constexpr int kSettingsScrollGutterDlg = 16;
constexpr int kSettingsContentWidthDlg = 344 + kSettingsScrollGutterDlg;
constexpr int kSettingsContentHeightDlg = 440;
constexpr int kSettingsMinWidthDlg = 280;
constexpr int kSettingsMinHeightDlg = 200;

void mapDialogUnits(HWND dlg, int widthDlg, int heightDlg, int& widthPx, int& heightPx) {
    RECT rect{0, 0, widthDlg, heightDlg};
    MapDialogRect(dlg, &rect);
    widthPx = rect.right;
    heightPx = rect.bottom;
}

int scrollPageLimit(int contentPx, LONG clientPx) {
    return std::max(0, contentPx - static_cast<int>(clientPx));
}

void initSettingsScrollMetrics(HWND dlg, SettingsWindowData& data) {
    mapDialogUnits(dlg, kSettingsContentWidthDlg, kSettingsContentHeightDlg,
                   data.contentWidthPx, data.contentHeightPx);
    int minClientW = 0;
    int minClientH = 0;
    mapDialogUnits(dlg, kSettingsMinWidthDlg, kSettingsMinHeightDlg, minClientW, minClientH);
    RECT frame{0, 0, minClientW, minClientH};
    const DWORD style = static_cast<DWORD>(GetWindowLongPtrW(dlg, GWL_STYLE));
    const DWORD exStyle = static_cast<DWORD>(GetWindowLongPtrW(dlg, GWL_EXSTYLE));
    AdjustWindowRectEx(&frame, style, FALSE, exStyle);
    data.minTrackWidthPx = frame.right - frame.left;
    data.minTrackHeightPx = frame.bottom - frame.top;
}

void applyScrollBar(HWND dlg, int bar, int contentPx, LONG clientPx, int pos) {
    const bool needed = scrollPageLimit(contentPx, clientPx) > 0;
    SCROLLINFO si{};
    si.cbSize = sizeof(si);
    si.fMask = SIF_RANGE | SIF_PAGE | SIF_POS | SIF_DISABLENOSCROLL;
    si.nMin = 0;
    si.nMax = std::max(0, contentPx - 1);
    si.nPage = static_cast<UINT>(std::max(1L, clientPx));
    si.nPos = pos;
    SetScrollInfo(dlg, bar, &si, TRUE);
    ShowScrollBar(dlg, bar, needed ? TRUE : FALSE);
}

void syncSettingsScrollBars(HWND dlg, SettingsWindowData& data) {
    RECT client{};
    GetClientRect(dlg, &client);
    data.scrollX = std::clamp(data.scrollX, 0, scrollPageLimit(data.contentWidthPx, client.right));
    data.scrollY = std::clamp(data.scrollY, 0, scrollPageLimit(data.contentHeightPx, client.bottom));

    applyScrollBar(dlg, SB_VERT, data.contentHeightPx, client.bottom, data.scrollY);
    GetClientRect(dlg, &client);
    data.scrollX = std::clamp(data.scrollX, 0, scrollPageLimit(data.contentWidthPx, client.right));
    applyScrollBar(dlg, SB_HORZ, data.contentWidthPx, client.right, data.scrollX);
}

void scrollSettingsBy(HWND dlg, SettingsWindowData& data, int dx, int dy) {
    RECT client{};
    GetClientRect(dlg, &client);
    const int oldX = data.scrollX;
    const int oldY = data.scrollY;
    data.scrollX = std::clamp(data.scrollX + dx, 0, scrollPageLimit(data.contentWidthPx, client.right));
    data.scrollY = std::clamp(data.scrollY + dy, 0, scrollPageLimit(data.contentHeightPx, client.bottom));
    const int moveX = oldX - data.scrollX;
    const int moveY = oldY - data.scrollY;
    if (moveX || moveY) {
        ScrollWindow(dlg, moveX, moveY, nullptr, nullptr);
        SetScrollPos(dlg, SB_HORZ, data.scrollX, TRUE);
        SetScrollPos(dlg, SB_VERT, data.scrollY, TRUE);
        UpdateWindow(dlg);
    }
}

bool handleSettingsScroll(HWND dlg, SettingsWindowData& data, int bar, UINT code, int thumbPos) {
    RECT client{};
    GetClientRect(dlg, &client);
    const bool vertical = bar == SB_VERT;
    const int page = vertical ? client.bottom : client.right;
    constexpr int kLine = 16;
    int target = vertical ? data.scrollY : data.scrollX;
    const int content = vertical ? data.contentHeightPx : data.contentWidthPx;
    if (vertical) {
        switch (code) {
        case SB_LINEUP:
            target -= kLine;
            break;
        case SB_LINEDOWN:
            target += kLine;
            break;
        case SB_PAGEUP:
            target -= page;
            break;
        case SB_PAGEDOWN:
            target += page;
            break;
        case SB_THUMBTRACK:
        case SB_THUMBPOSITION:
            target = thumbPos;
            break;
        default:
            return false;
        }
    } else {
        switch (code) {
        case SB_LINELEFT:
            target -= kLine;
            break;
        case SB_LINERIGHT:
            target += kLine;
            break;
        case SB_PAGELEFT:
            target -= page;
            break;
        case SB_PAGERIGHT:
            target += page;
            break;
        case SB_THUMBTRACK:
        case SB_THUMBPOSITION:
            target = thumbPos;
            break;
        default:
            return false;
        }
    }
    target = std::clamp(target, 0, scrollPageLimit(content, page));
    if (vertical) {
        const int dy = data.scrollY - target;
        data.scrollY = target;
        if (dy) {
            ScrollWindow(dlg, 0, dy, nullptr, nullptr);
            SetScrollPos(dlg, SB_VERT, target, TRUE);
        }
    } else {
        const int dx = data.scrollX - target;
        data.scrollX = target;
        if (dx) {
            ScrollWindow(dlg, dx, 0, nullptr, nullptr);
            SetScrollPos(dlg, SB_HORZ, target, TRUE);
        }
    }
    return true;
}

using AliasList = std::vector<std::pair<std::string, std::vector<std::string>>>;

std::wstring trim(std::wstring text) {
    while (!text.empty() && iswspace(text.front())) text.erase(text.begin());
    while (!text.empty() && iswspace(text.back())) text.pop_back();
    return text;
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

std::wstring windowText(HWND edit) {
    const int n = GetWindowTextLengthW(edit);
    if (n <= 0) return {};
    std::wstring text(static_cast<size_t>(n) + 1, L'\0');
    GetWindowTextW(edit, text.data(), n + 1);
    text.resize(wcslen(text.c_str()));
    return trim(text);
}

int parseWindowInt(HWND edit, int fallback) {
    const std::wstring text = windowText(edit);
    if (text.empty()) return fallback;
    try {
        return std::stoi(narrow(text));
    } catch (...) {
        return fallback;
    }
}

void setText(HWND dlg, int id, const std::wstring& text) {
    SetWindowTextW(GetDlgItem(dlg, id), text.c_str());
}

std::string readFile(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) return {};
    std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    if (text.size() >= 3 &&
        static_cast<unsigned char>(text[0]) == 0xEF &&
        static_cast<unsigned char>(text[1]) == 0xBB &&
        static_cast<unsigned char>(text[2]) == 0xBF) {
        text.erase(0, 3);
    }
    return text;
}

// String value, or a JSON array of strings joined with spaces for the text box.
std::string fieldText(const std::string& json, const std::string& key) {
    const std::string needle = "\"" + key + "\"";
    size_t p = json.find(needle);
    if (p == std::string::npos) return {};
    p = json.find(':', p + needle.size());
    if (p == std::string::npos) return {};
    ++p;
    while (p < json.size() && std::isspace(static_cast<unsigned char>(json[p]))) ++p;
    if (p >= json.size()) return {};
    if (json[p] == '"') return jsonGetString(json, key);
    if (json[p] != '[') return {};
    std::string joined;
    ++p;
    while (p < json.size() && json[p] != ']') {
        while (p < json.size() && json[p] != '"' && json[p] != ']') ++p;
        if (p >= json.size() || json[p] == ']') break;
        std::string item;
        for (++p; p < json.size() && json[p] != '"'; ++p) {
            if (json[p] == '\\' && p + 1 < json.size()) {
                ++p;
                item.push_back(json[p] == 'n' ? '\n' : json[p]);
            } else {
                item.push_back(json[p]);
            }
        }
        if (p < json.size() && json[p] == '"') ++p;
        if (!item.empty()) {
            if (!joined.empty()) joined.push_back(' ');
            joined += item;
        }
    }
    return joined;
}

bool readJsonString(const std::string& json, size_t& p, std::string& out) {
    if (p >= json.size() || json[p] != '"') return false;
    out.clear();
    for (++p; p < json.size(); ++p) {
        const char c = json[p];
        if (c == '"') {
            ++p;
            return true;
        }
        if (c != '\\') {
            out.push_back(c);
            continue;
        }
        if (++p >= json.size()) return false;
        switch (json[p]) {
        case 'n': out.push_back('\n'); break;
        case 't': out.push_back('\t'); break;
        case 'r': out.push_back('\r'); break;
        case 'u': {
            if (p + 4 >= json.size()) return false;
            unsigned code = 0;
            try {
                code = static_cast<unsigned>(std::stoul(json.substr(p + 1, 4), nullptr, 16));
            } catch (...) {
                return false;
            }
            p += 4;
            if (code < 0x80) {
                out.push_back(static_cast<char>(code));
            } else if (code < 0x800) {
                out.push_back(static_cast<char>(0xC0 | (code >> 6)));
                out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
            } else {
                out.push_back(static_cast<char>(0xE0 | (code >> 12)));
                out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
                out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
            }
            break;
        }
        default: out.push_back(json[p]); break;
        }
    }
    return false;
}

void skipSpace(const std::string& json, size_t& p) {
    while (p < json.size() && std::isspace(static_cast<unsigned char>(json[p]))) ++p;
}

// Reads the "color_space_aliases" object: {"name": ["alias", ...], ...}.
AliasList loadAliases(const std::string& json) {
    AliasList result;
    const std::string needle = "\"color_space_aliases\"";
    size_t p = json.find(needle);
    if (p == std::string::npos) return result;
    p = json.find(':', p + needle.size());
    if (p == std::string::npos) return result;
    ++p;
    skipSpace(json, p);
    if (p >= json.size() || json[p] != '{') return result;
    ++p;
    while (true) {
        skipSpace(json, p);
        if (p >= json.size() || json[p] == '}') break;
        if (json[p] == ',') { ++p; continue; }
        std::string name;
        if (!readJsonString(json, p, name)) break;
        skipSpace(json, p);
        if (p >= json.size() || json[p] != ':') break;
        ++p;
        skipSpace(json, p);
        if (p >= json.size() || json[p] != '[') break;
        ++p;
        std::vector<std::string> names;
        while (true) {
            skipSpace(json, p);
            if (p >= json.size()) break;
            if (json[p] == ']') { ++p; break; }
            if (json[p] == ',') { ++p; continue; }
            std::string item;
            if (!readJsonString(json, p, item)) { p = json.size(); break; }
            names.push_back(item);
        }
        result.emplace_back(name, names);
    }
    return result;
}

std::string trimAscii(const std::string& text) {
    size_t b = 0, e = text.size();
    while (b < e && std::isspace(static_cast<unsigned char>(text[b]))) ++b;
    while (e > b && std::isspace(static_cast<unsigned char>(text[e - 1]))) --e;
    return text.substr(b, e - b);
}

// One line per color space: "name = alias, alias".
std::wstring aliasesToText(const AliasList& aliases) {
    std::string text;
    for (const auto& entry : aliases) {
        if (!text.empty()) text += "\r\n";
        text += entry.first + " = ";
        for (size_t i = 0; i < entry.second.size(); ++i) {
            if (i) text += ", ";
            text += entry.second[i];
        }
    }
    return widen(text);
}

bool parseAliasText(const std::wstring& wide, AliasList& out, std::wstring& problem) {
    out.clear();
    const std::string text = narrow(wide);
    size_t start = 0;
    int lineNo = 0;
    while (start <= text.size()) {
        size_t end = text.find('\n', start);
        if (end == std::string::npos) end = text.size();
        const std::string line = trimAscii(text.substr(start, end - start));
        start = end + 1;
        ++lineNo;
        if (line.empty()) continue;
        const size_t eq = line.find('=');
        std::string name;
        std::vector<std::string> names;
        if (eq != std::string::npos) {
            name = trimAscii(line.substr(0, eq));
            const std::string rest = line.substr(eq + 1);
            size_t from = 0;
            while (from <= rest.size()) {
                size_t comma = rest.find(',', from);
                if (comma == std::string::npos) comma = rest.size();
                const std::string alias = trimAscii(rest.substr(from, comma - from));
                if (!alias.empty()) names.push_back(alias);
                from = comma + 1;
            }
        }
        if (name.empty() || names.empty()) {
            problem = L"Color space line " + std::to_wstring(lineNo) +
                      L" should look like:  sRGB = sRGB, Output - sRGB";
            return false;
        }
        auto existing = std::find_if(out.begin(), out.end(),
                                     [&](const auto& entry) { return entry.first == name; });
        if (existing == out.end()) out.emplace_back(name, names);
        else existing->second.insert(existing->second.end(), names.begin(), names.end());
    }
    return true;
}

Form loadForm() {
    Form form;
    form.url = L"http://127.0.0.1:8188";
    const std::string json = readFile(bridgeConfigFile());
    if (!json.empty()) {
        auto take = [&](int, const char* key) {
            return trim(widen(fieldText(json, key)));
        };
        if (std::wstring v = take(0, "comfy_dir"); !v.empty()) form.comfyDir = v;
        if (std::wstring v = take(0, "comfy_python"); !v.empty()) form.comfyPython = v;
        if (std::wstring v = take(0, "comfy_url"); !v.empty()) form.url = v;
        form.extra = take(0, "extra_args");
        if (std::wstring v = take(0, "daemon_python"); !v.empty()) form.daemonPython = v;
        if (std::wstring v = take(0, "daemon_src"); !v.empty()) form.daemonSrc = v;
        if (std::wstring v = take(0, "results_export_dir"); !v.empty()) form.resultsExportDir = v;
        if (std::wstring v = take(0, "natron_exe"); !v.empty()) form.natronExe = v;
        form.comfyOutputKeep = jsonGetInt(json, "comfy_output_keep", form.comfyOutputKeep);
        form.comfyInputKeep = jsonGetInt(json, "comfy_input_keep", form.comfyOutputKeep);
        form.sessionKeep = jsonGetInt(json, "session_keep", form.sessionKeep);
        form.colorAliases = aliasesToText(loadAliases(json));
        const std::string upload = fieldText(json, "upload_format");
        if (!upload.empty()) form.uploadFormat = upload;
        if (fieldText(json, "language") == "es") form.language = "es";
    }
    if (form.comfyPython.empty()) form.comfyPython = detectComfyPython(form.comfyDir);
    if (form.daemonPython.empty()) form.daemonPython = form.comfyPython;
    if (form.daemonSrc.empty()) {
        const auto bundled = bundledBridgeRoot();
        if (!bundled.empty()) form.daemonSrc = bundled.wstring();
    }
    return form;
}

bool writeForm(const Form& form, std::string& error) {
    const auto path = bridgeConfigFile();
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    if (ec) {
        error = "Could not create the settings folder.";
        return false;
    }

    AliasList aliases;
    std::wstring aliasProblem;
    if (!parseAliasText(form.colorAliases, aliases, aliasProblem)) {
        error = narrow(aliasProblem);
        return false;
    }
    // Settings the dialog has no box for are carried over from the current file.
    constexpr int kNoValue = std::numeric_limits<int>::min();
    const std::string existing = readFile(path);
    const int chunkFrames = jsonGetInt(existing, "sequence_chunk_frames", kNoValue);
    const std::string ioPack = jsonGetString(existing, "sequence_io_pack");

    std::string json = "{\n";
    json += "  \"comfy_dir\": " + jsonEscape(narrow(form.comfyDir)) + ",\n";
    json += "  \"comfy_python\": " + jsonEscape(narrow(form.comfyPython)) + ",\n";
    json += "  \"comfy_url\": " + jsonEscape(narrow(form.url)) + ",\n";
    if (form.extra.empty()) json += "  \"extra_args\": [],\n";
    else json += "  \"extra_args\": " + jsonEscape(narrow(form.extra)) + ",\n";
    json += "  \"daemon_python\": " + jsonEscape(narrow(form.daemonPython)) + ",\n";
    json += "  \"daemon_src\": " + jsonEscape(narrow(form.daemonSrc)) + ",\n";
    const std::string upload = form.uploadFormat.empty() ? "exr" : form.uploadFormat;
    json += "  \"upload_format\": " + jsonEscape(upload) + ",\n";
    json += "  \"results_export_dir\": " + jsonEscape(narrow(form.resultsExportDir)) + ",\n";
    json += "  \"comfy_input_keep\": " + std::to_string(std::max(0, form.comfyInputKeep)) + ",\n";
    json += "  \"comfy_output_keep\": " + std::to_string(std::max(0, form.comfyOutputKeep)) + ",\n";
    json += "  \"session_keep\": " + std::to_string(std::max(0, form.sessionKeep)) + ",\n";
    json += "  \"language\": " + jsonEscape(form.language) + ",\n";
    if (chunkFrames != kNoValue)
        json += "  \"sequence_chunk_frames\": " + std::to_string(chunkFrames) + ",\n";
    if (!ioPack.empty()) json += "  \"sequence_io_pack\": " + jsonEscape(ioPack) + ",\n";
    json += "  \"color_space_aliases\": {";
    for (size_t i = 0; i < aliases.size(); ++i) {
        json += i ? ",\n    " : "\n    ";
        json += jsonEscape(aliases[i].first) + ": [";
        for (size_t j = 0; j < aliases[i].second.size(); ++j) {
            if (j) json += ", ";
            json += jsonEscape(aliases[i].second[j]);
        }
        json += "]";
    }
    json += aliases.empty() ? "},\n" : "\n  },\n";
    json += "  \"natron_exe\": " + jsonEscape(narrow(form.natronExe)) + "\n";
    json += "}\n";

    const auto tmp = path.wstring() + L".tmp";
    {
        std::ofstream out(std::filesystem::path(tmp), std::ios::binary | std::ios::trunc);
        if (!out) {
            error = "Could not write settings.";
            return false;
        }
        out.write(json.data(), static_cast<std::streamsize>(json.size()));
        if (!out) {
            error = "Could not write settings.";
            return false;
        }
    }
    if (!MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        DeleteFileW(tmp.c_str());
        error = "Could not save settings.";
        return false;
    }
    {
        const auto src = natronInitGuiSnippetPath();
        const auto dest = path.parent_path() / "natron_initgui_snippet.py";
        std::error_code copyEc;
        if (std::filesystem::is_regular_file(src, copyEc))
            std::filesystem::copy_file(src, dest, std::filesystem::copy_options::overwrite_existing, copyEc);
    }
    installNatronReadHook();
    return true;
}

bool fileExists(const std::wstring& path) {
    std::error_code ec;
    return std::filesystem::is_regular_file(std::filesystem::path(path), ec);
}

bool dirHasFile(const std::wstring& dir, const wchar_t* relative) {
    std::error_code ec;
    return std::filesystem::is_regular_file(std::filesystem::path(dir) / relative, ec);
}

std::wstring explain(const Form& form) {
    if (form.comfyDir.empty() || !dirHasFile(form.comfyDir, L"main.py"))
        return L"Choose the ComfyUI folder. It is the folder that contains main.py.";
    if (form.comfyPython.empty() || !fileExists(form.comfyPython))
        return L"Choose ComfyUI's Python. It is often venv\\Scripts\\python.exe inside the ComfyUI folder.";
    if (form.url.rfind(L"http://", 0) != 0 && form.url.rfind(L"https://", 0) != 0)
        return L"The address should look like http://127.0.0.1:8188.";
    if (form.daemonPython.empty() || !fileExists(form.daemonPython))
        return L"ComfyUI's Python was not found. Choose the ComfyUI folder again, or browse to its python.exe.";
    if (form.daemonSrc.empty() || !dirHasFile(form.daemonSrc, L"daemon\\__main__.py"))
        return L"The bridge files inside the plugin were not found. Reinstall the plugin, or choose the bridge folder.";
    AliasList aliases;
    std::wstring aliasProblem;
    if (!parseAliasText(form.colorAliases, aliases, aliasProblem)) return aliasProblem;
    return {};
}

void setInitialFolder(IFileDialog* dialog, const std::wstring& current, bool currentIsFile) {
    if (current.empty()) return;
    std::filesystem::path folder(current);
    if (currentIsFile) folder = folder.parent_path();
    std::error_code ec;
    if (folder.empty() || !std::filesystem::is_directory(folder, ec)) return;
    IShellItem* item = nullptr;
    if (FAILED(SHCreateItemFromParsingName(folder.c_str(), nullptr, IID_PPV_ARGS(&item)))) return;
    dialog->SetFolder(item);
    item->Release();
}

std::wstring pickFolder(HWND owner, const wchar_t* title, const std::wstring& current) {
    IFileDialog* dialog = nullptr;
    if (FAILED(CoCreateInstance(CLSID_FileOpenDialog, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&dialog))))
        return {};
    DWORD options = 0;
    dialog->GetOptions(&options);
    dialog->SetOptions(options | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST);
    dialog->SetTitle(title);
    setInitialFolder(dialog, current, false);
    std::wstring chosen;
    if (SUCCEEDED(dialog->Show(owner))) {
        IShellItem* item = nullptr;
        if (SUCCEEDED(dialog->GetResult(&item))) {
            PWSTR path = nullptr;
            if (SUCCEEDED(item->GetDisplayName(SIGDN_FILESYSPATH, &path)) && path) {
                chosen = path;
                CoTaskMemFree(path);
            }
            item->Release();
        }
    }
    dialog->Release();
    return chosen;
}

std::wstring pickPython(HWND owner, const wchar_t* title, const std::wstring& current) {
    IFileDialog* dialog = nullptr;
    if (FAILED(CoCreateInstance(CLSID_FileOpenDialog, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&dialog))))
        return {};
    DWORD options = 0;
    dialog->GetOptions(&options);
    dialog->SetOptions(options | FOS_FORCEFILESYSTEM | FOS_FILEMUSTEXIST | FOS_PATHMUSTEXIST);
    dialog->SetTitle(title);
    const COMDLG_FILTERSPEC filters[] = {
        {L"Python", L"python.exe;python3.exe"},
        {L"Programs", L"*.exe"},
    };
    dialog->SetFileTypes(2, filters);
    setInitialFolder(dialog, current, true);
    std::wstring chosen;
    if (SUCCEEDED(dialog->Show(owner))) {
        IShellItem* item = nullptr;
        if (SUCCEEDED(dialog->GetResult(&item))) {
            PWSTR path = nullptr;
            if (SUCCEEDED(item->GetDisplayName(SIGDN_FILESYSPATH, &path)) && path) {
                chosen = path;
                CoTaskMemFree(path);
            }
            item->Release();
        }
    }
    dialog->Release();
    return chosen;
}

void applyComfyFolder(HWND dlg, const std::wstring& comfyDir) {
    const std::wstring python = detectComfyPython(comfyDir);
    setText(dlg, kEditComfyDir, comfyDir);
    setText(dlg, kEditComfyPython, python);
    setText(dlg, kEditDaemonPython, python);
    const auto bundled = bundledBridgeRoot();
    if (!bundled.empty()) setText(dlg, kEditDaemonSrc, bundled.wstring());
}

Form readForm(HWND dlg) {
    Form form;
    form.comfyDir = windowText(GetDlgItem(dlg, kEditComfyDir));
    form.comfyPython = windowText(GetDlgItem(dlg, kEditComfyPython));
    form.url = windowText(GetDlgItem(dlg, kEditUrl));
    if (form.url.empty()) form.url = L"http://127.0.0.1:8188";
    form.extra = windowText(GetDlgItem(dlg, kEditExtra));
    form.daemonPython = windowText(GetDlgItem(dlg, kEditDaemonPython));
    form.daemonSrc = windowText(GetDlgItem(dlg, kEditDaemonSrc));
    form.resultsExportDir = windowText(GetDlgItem(dlg, kEditResultsExport));
    form.comfyInputKeep = std::max(0, parseWindowInt(GetDlgItem(dlg, kEditComfyInputKeep), form.comfyInputKeep));
    form.comfyOutputKeep = std::max(0, parseWindowInt(GetDlgItem(dlg, kEditComfyOutputKeep), form.comfyOutputKeep));
    form.sessionKeep = std::max(0, parseWindowInt(GetDlgItem(dlg, kEditSessionKeep), form.sessionKeep));
    form.natronExe = windowText(GetDlgItem(dlg, kEditNatronExe));
    form.colorAliases = windowText(GetDlgItem(dlg, kEditColorAliases));
    form.language = SendMessageW(GetDlgItem(dlg, kLanguage), CB_GETCURSEL, 0, 0) == 1 ? "es" : "en";
    return form;
}

void cue(HWND dlg, int id, const wchar_t* text) {
    SendMessageW(GetDlgItem(dlg, id), EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(text));
}

HWND addTooltips(HWND dlg, bool spanish) {
    INITCOMMONCONTROLSEX init{sizeof(init), ICC_WIN95_CLASSES};
    if (!InitCommonControlsEx(&init)) {
        OutputDebugStringW(L"GenPulse: could not initialize settings tooltips.\n");
        return nullptr;
    }
    HWND tips = CreateWindowExW(WS_EX_TOPMOST, TOOLTIPS_CLASSW, nullptr,
                                WS_POPUP | TTS_ALWAYSTIP | TTS_NOPREFIX,
                                CW_USEDEFAULT, CW_USEDEFAULT, CW_USEDEFAULT, CW_USEDEFAULT,
                                dlg, nullptr, GetModuleHandleW(nullptr), nullptr);
    if (!tips) {
        OutputDebugStringW(L"GenPulse: could not create settings tooltips.\n");
        return nullptr;
    }
    SendMessageW(tips, TTM_SETMAXTIPWIDTH, 0, 360);
    struct Tip { int id; const wchar_t* en; const wchar_t* es; };
    static const Tip entries[] = {
        {kEditComfyDir, L"ComfyUI folder containing main.py.", L"Carpeta de ComfyUI que contiene main.py."},
        {kEditComfyPython, L"Python executable used to run ComfyUI.", L"Ejecutable de Python que inicia ComfyUI."},
        {kEditUrl, L"Address used to connect to ComfyUI.", L"Dirección para conectar con ComfyUI."},
        {kEditExtra, L"Additional command-line options passed to ComfyUI.", L"Opciones adicionales de línea de comandos para ComfyUI."},
        {kEditDaemonPython, L"Python executable used to run the bridge.", L"Ejecutable de Python que inicia el puente."},
        {kEditDaemonSrc, L"Folder containing the bridge's daemon and core files.", L"Carpeta que contiene los archivos daemon y core del puente."},
        {kEditResultsExport, L"Default parent folder for saved results when the node has no save path.", L"Carpeta predeterminada para los resultados si el nodo no tiene una ruta de guardado."},
        {kEditComfyInputKeep, L"Number of recent ComfyUI input groups to retain.", L"Número de grupos de entradas recientes de ComfyUI que se conservan."},
        {kEditComfyOutputKeep, L"Number of recent ComfyUI output runs to retain.", L"Número de ejecuciones de salida recientes de ComfyUI que se conservan."},
        {kEditSessionKeep, L"Number of recent session records to retain.", L"Número de registros de sesiones recientes que se conservan."},
        {kEditNatronExe, L"Optional Natron executable used for automatic Read insertion.", L"Ejecutable opcional de Natron para insertar un nodo Read automáticamente."},
        {kEditColorAliases, L"Map color-space names to Natron aliases, one entry per line.", L"Asocia nombres de espacios de color con alias de Natron, uno por línea."},
        {kLanguage, L"", L""},
        {kBrowseComfyDir, L"Select the ComfyUI folder.", L"Seleccionar la carpeta de ComfyUI."},
        {kBrowseComfyPython, L"Select the ComfyUI Python executable.", L"Seleccionar el ejecutable de Python de ComfyUI."},
        {kBrowseDaemonPython, L"Select the bridge Python executable.", L"Seleccionar el ejecutable de Python del puente."},
        {kBrowseDaemonSrc, L"Select the bridge folder.", L"Seleccionar la carpeta del puente."},
        {kBrowseResultsExport, L"Select the default parent folder for saved results.", L"Seleccionar la carpeta predeterminada para los resultados."},
        {kBrowseNatronExe, L"Select the Natron executable.", L"Seleccionar el ejecutable de Natron."},
        {IDOK, L"Validate and save these settings.", L"Validar y guardar esta configuración."},
        {IDCANCEL, L"Close without saving changes.", L"Cerrar sin guardar los cambios."},
    };
    static std::wstring languageTipText;
    languageTipText = languageTip(spanish);
    for (const auto& entry : entries) {
        HWND control = GetDlgItem(dlg, entry.id);
        TOOLINFOW tool{};
        tool.cbSize = sizeof(tool);
        tool.uFlags = TTF_IDISHWND | TTF_SUBCLASS;
        tool.hwnd = dlg;
        tool.uId = reinterpret_cast<UINT_PTR>(control);
        const wchar_t* tipText = spanish ? entry.es : entry.en;
        if (entry.id == kLanguage)
            tipText = languageTipText.c_str();
        tool.lpszText = const_cast<wchar_t*>(tipText);
        if (!control || !SendMessageW(tips, TTM_ADDTOOLW, 0, reinterpret_cast<LPARAM>(&tool)))
            OutputDebugStringW(L"GenPulse: could not register a settings tooltip.\n");
    }
    return tips;
}

void paintSettingsCorners(HWND control, HDC target) {
    RECT bounds{};
    if (!GetWindowRect(control, &bounds)) {
        OutputDebugStringW(L"GenPulse: could not measure a settings control.\n");
        return;
    }
    bounds = {0, 0, bounds.right - bounds.left, bounds.bottom - bounds.top};
    const int diameter = settingsCornerDiameter(GetParent(control));
    if (!diameter) return;
    HRGN region = CreateRoundRectRgn(0, 0, bounds.right + 1, bounds.bottom + 1,
                                      diameter, diameter);
    if (!region) {
        OutputDebugStringW(L"GenPulse: could not create rounded settings corners.\n");
        return;
    }
    HDC dc = target ? target : GetWindowDC(control);
    if (!dc) {
        DeleteObject(region);
        OutputDebugStringW(L"GenPulse: could not draw rounded settings corners.\n");
        return;
    }
    const int saved = SaveDC(dc);
    if (saved && ExtSelectClipRgn(dc, region, RGN_DIFF) != ERROR) {
        HWND parent = GetParent(control);
        HBRUSH background = reinterpret_cast<HBRUSH>(
            SendMessageW(parent, WM_CTLCOLORDLG, reinterpret_cast<WPARAM>(dc),
                         reinterpret_cast<LPARAM>(parent)));
        FillRect(dc, &bounds, background ? background : GetSysColorBrush(COLOR_BTNFACE));
    } else {
        OutputDebugStringW(L"GenPulse: could not clip rounded settings corners.\n");
    }
    if (saved) RestoreDC(dc, saved);
    if (!target) ReleaseDC(control, dc);
    DeleteObject(region);
}

LRESULT CALLBACK roundedSettingsControlProc(HWND control, UINT message, WPARAM wp, LPARAM lp,
                                            UINT_PTR subclassId, DWORD_PTR) {
    if (message == WM_NCDESTROY) {
        RemoveWindowSubclass(control, roundedSettingsControlProc, subclassId);
        return DefSubclassProc(control, message, wp, lp);
    }
    const LRESULT result = DefSubclassProc(control, message, wp, lp);
    if (message == WM_PAINT || message == WM_NCPAINT)
        paintSettingsCorners(control, nullptr);
    else if (message == WM_PRINT && wp)
        paintSettingsCorners(control, reinterpret_cast<HDC>(wp));
    return result;
}

BOOL CALLBACK roundSettingsChild(HWND control, LPARAM) {
    wchar_t className[16]{};
    GetClassNameW(control, className, 16);
    if (lstrcmpiW(className, L"Edit") != 0 &&
        lstrcmpiW(className, L"Button") != 0 &&
        lstrcmpiW(className, L"ComboBox") != 0)
        return TRUE;
    if (!SetWindowSubclass(control, roundedSettingsControlProc, 1, 0))
        OutputDebugStringW(L"GenPulse: could not style settings control corners.\n");
    return TRUE;
}

void refreshSettingsTheme(HWND dlg, SettingsWindowData& data) {
    data.theme.refresh(dlg);
    if (data.tooltips) {
        SetWindowTheme(data.tooltips, data.theme.dark() ? L"" : nullptr,
                       data.theme.dark() ? L"" : nullptr);
        SendMessageW(data.tooltips, TTM_SETTIPBKCOLOR,
                     data.theme.dark() ? RGB(45, 45, 45) : GetSysColor(COLOR_INFOBK), 0);
        SendMessageW(data.tooltips, TTM_SETTIPTEXTCOLOR,
                     data.theme.dark() ? RGB(240, 240, 240) : GetSysColor(COLOR_INFOTEXT), 0);
    }
}

INT_PTR CALLBACK dialogProc(HWND dlg, UINT msg, WPARAM wp, LPARAM lp) {
    auto* data = reinterpret_cast<SettingsWindowData*>(GetWindowLongPtrW(dlg, DWLP_USER));
    switch (msg) {
    case WM_INITDIALOG: {
        data = reinterpret_cast<SettingsWindowData*>(lp);
        SetWindowLongPtrW(dlg, DWLP_USER, reinterpret_cast<LONG_PTR>(data));
        const Form form = loadForm();
        HWND language = GetDlgItem(dlg, kLanguage);
        SendMessageW(language, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(L"English"));
        SendMessageW(language, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(L"Espa\u00f1ol"));
        SendMessageW(language, CB_SETCURSEL, form.language == "es" ? 1 : 0, 0);
        if (form.language == "es") {
            SetWindowTextW(dlg, L"Configuraci\u00f3n de GenPulse");
            const std::pair<int, const wchar_t*> labels[] = {
                {1100, L"Elige la carpeta de ComfyUI. Los dem\u00e1s campos se rellenan autom\u00e1ticamente."},
                {1101, L"Carpeta de ComfyUI"}, {1102, L"Python de ComfyUI"},
                {1103, L"Direcci\u00f3n"}, {1104, L"Opciones adicionales (opcional)"},
                {1105, L"Python del puente"}, {1106, L"Carpeta del puente"},
                {1107, L"Carpeta predeterminada para resultados"}, {1108, L"Conservar entradas"},
                {1109, L"Conservar salidas"}, {1112, L"Conservar sesiones"},
                {1110, L"Natron.exe (opcional, lectura autom\u00e1tica)"},
                {1111, L"Alias de espacios de color - uno por l\u00ednea: nombre = alias, alias"},
                {1113, L"Idioma"}, {IDOK, L"Guardar"}, {IDCANCEL, L"Cancelar"},
                {kBrowseComfyDir, L"Examinar..."}, {kBrowseComfyPython, L"Examinar..."},
                {kBrowseDaemonPython, L"Examinar..."}, {kBrowseDaemonSrc, L"Examinar..."},
                {kBrowseResultsExport, L"Examinar..."}, {kBrowseNatronExe, L"Examinar..."},
            };
            for (const auto& entry : labels) setText(dlg, entry.first, entry.second);
        }
        setText(dlg, kEditComfyDir, form.comfyDir);
        setText(dlg, kEditComfyPython, form.comfyPython);
        setText(dlg, kEditUrl, form.url);
        setText(dlg, kEditExtra, form.extra);
        setText(dlg, kEditDaemonPython, form.daemonPython);
        setText(dlg, kEditDaemonSrc, form.daemonSrc);
        setText(dlg, kEditResultsExport, form.resultsExportDir);
        setText(dlg, kEditComfyInputKeep, std::to_wstring(std::max(0, form.comfyInputKeep)));
        setText(dlg, kEditComfyOutputKeep, std::to_wstring(std::max(0, form.comfyOutputKeep)));
        setText(dlg, kEditSessionKeep, std::to_wstring(std::max(0, form.sessionKeep)));
        setText(dlg, kEditNatronExe, form.natronExe);
        setText(dlg, kEditColorAliases, form.colorAliases);
        cue(dlg, kEditComfyDir, L"Folder that contains main.py");
        cue(dlg, kEditResultsExport, L"(Defaults to 'Documents' if empty)");
        cue(dlg, kEditComfyInputKeep, L"Input groups to keep (default 25)");
        cue(dlg, kEditComfyOutputKeep, L"Output runs to keep (default 25)");
        cue(dlg, kEditSessionKeep, L"Session records to keep (default 50)");
        cue(dlg, kEditNatronExe, L"Optional — paste initGui snippet from the plugin bundle for auto Read");
        cue(dlg, kEditComfyPython, L"Filled from the ComfyUI folder");
        cue(dlg, kEditExtra, L"Only if ComfyUI needs extra flags");
        cue(dlg, kEditDaemonPython, L"Same as ComfyUI's Python unless you change it");
        cue(dlg, kEditDaemonSrc, L"Inside the plugin unless you change it");
        EnumChildWindows(dlg, roundSettingsChild, 0);
        data->tooltips = addTooltips(dlg, form.language == "es");
        refreshSettingsTheme(dlg, *data);
        applyWindowIcon(dlg);
        initSettingsScrollMetrics(dlg, *data);
        syncSettingsScrollBars(dlg, *data);
        return TRUE;
    }
    case WM_GETMINMAXINFO: {
        if (!data) break;
        auto* info = reinterpret_cast<MINMAXINFO*>(lp);
        if (data->minTrackWidthPx > 0) info->ptMinTrackSize.x = data->minTrackWidthPx;
        if (data->minTrackHeightPx > 0) info->ptMinTrackSize.y = data->minTrackHeightPx;
        return TRUE;
    }
    case WM_SIZE:
        if (data) syncSettingsScrollBars(dlg, *data);
        return FALSE;
    case WM_VSCROLL: {
        if (!data) break;
        SCROLLINFO si{};
        si.cbSize = sizeof(si);
        si.fMask = SIF_TRACKPOS;
        GetScrollInfo(dlg, SB_VERT, &si);
        int thumb = si.nTrackPos;
        if (LOWORD(wp) == SB_THUMBPOSITION) thumb = HIWORD(wp);
        if (handleSettingsScroll(dlg, *data, SB_VERT, LOWORD(wp), thumb)) return TRUE;
        break;
    }
    case WM_HSCROLL: {
        if (!data) break;
        SCROLLINFO si{};
        si.cbSize = sizeof(si);
        si.fMask = SIF_TRACKPOS;
        GetScrollInfo(dlg, SB_HORZ, &si);
        int thumb = si.nTrackPos;
        if (LOWORD(wp) == SB_THUMBPOSITION) thumb = HIWORD(wp);
        if (handleSettingsScroll(dlg, *data, SB_HORZ, LOWORD(wp), thumb)) return TRUE;
        break;
    }
    case WM_MOUSEWHEEL:
        if (data) {
            const int step = (GET_WHEEL_DELTA_WPARAM(wp) / WHEEL_DELTA) * 48;
            scrollSettingsBy(dlg, *data, 0, step);
            return TRUE;
        }
        break;
    case WM_SETTINGCHANGE:
    case WM_SYSCOLORCHANGE:
    case WM_THEMECHANGED:
        if (data) refreshSettingsTheme(dlg, *data);
        return FALSE;
    case WM_CTLCOLORDLG:
        if (data && data->theme.dark())
            return reinterpret_cast<INT_PTR>(data->theme.background());
        break;
    case WM_CTLCOLORSTATIC:
    case WM_CTLCOLOREDIT:
    case WM_CTLCOLORLISTBOX:
        if (data) {
            HBRUSH brush = data->theme.controlColor(msg, reinterpret_cast<HDC>(wp),
                                                    reinterpret_cast<HWND>(lp));
            if (brush) return reinterpret_cast<INT_PTR>(brush);
        }
        break;
    case WM_MEASUREITEM: {
        auto* item = reinterpret_cast<MEASUREITEMSTRUCT*>(lp);
        if (item && item->CtlID == kLanguage) {
            HDC dc = GetDC(dlg);
            if (dc) {
                HFONT font = reinterpret_cast<HFONT>(SendMessageW(dlg, WM_GETFONT, 0, 0));
                HGDIOBJ previous = font ? SelectObject(dc, font) : nullptr;
                TEXTMETRICW metrics{};
                if (GetTextMetricsW(dc, &metrics)) item->itemHeight = metrics.tmHeight + 4;
                if (previous) SelectObject(dc, previous);
                ReleaseDC(dlg, dc);
            }
            return TRUE;
        }
        break;
    }
    case WM_DRAWITEM: {
        auto* item = reinterpret_cast<DRAWITEMSTRUCT*>(lp);
        if (data && item && item->CtlID == kLanguage && item->CtlType == ODT_COMBOBOX) {
            data->theme.drawComboItem(*item);
            return TRUE;
        }
        break;
    }
    case WM_NOTIFY: {
        auto* header = reinterpret_cast<NMHDR*>(lp);
        if (data && header && header->code == NM_CUSTOMDRAW) {
            wchar_t className[16]{};
            GetClassNameW(header->hwndFrom, className, 16);
            if (lstrcmpiW(className, L"Button") == 0) {
                const LRESULT result = data->theme.drawButton(*reinterpret_cast<NMCUSTOMDRAW*>(lp));
                SetWindowLongPtrW(dlg, DWLP_MSGRESULT, result);
                return TRUE;
            }
        }
        break;
    }
    case WM_COMMAND: {
        const int id = LOWORD(wp);
        if (id == kBrowseComfyDir) {
            const std::wstring chosen = pickFolder(dlg, L"Select the ComfyUI folder", windowText(GetDlgItem(dlg, kEditComfyDir)));
            if (!chosen.empty()) applyComfyFolder(dlg, chosen);
            return TRUE;
        }
        if (id == kBrowseComfyPython) {
            const std::wstring previous = windowText(GetDlgItem(dlg, kEditComfyPython));
            const std::wstring chosen = pickPython(dlg, L"Select ComfyUI's Python", previous);
            if (!chosen.empty()) {
                const std::wstring daemon = windowText(GetDlgItem(dlg, kEditDaemonPython));
                setText(dlg, kEditComfyPython, chosen);
                if (daemon.empty() || daemon == previous) setText(dlg, kEditDaemonPython, chosen);
            }
            return TRUE;
        }
        if (id == kBrowseDaemonPython) {
            const std::wstring chosen = pickPython(dlg, L"Select the Python that runs the bridge", windowText(GetDlgItem(dlg, kEditDaemonPython)));
            if (!chosen.empty()) setText(dlg, kEditDaemonPython, chosen);
            return TRUE;
        }
        if (id == kBrowseDaemonSrc) {
            const std::wstring chosen = pickFolder(dlg, L"Select the bridge folder (01_src)", windowText(GetDlgItem(dlg, kEditDaemonSrc)));
            if (!chosen.empty()) setText(dlg, kEditDaemonSrc, chosen);
            return TRUE;
        }
        if (id == kBrowseResultsExport) {
            const std::wstring chosen = pickFolder(dlg, L"Default parent folder for saved results", windowText(GetDlgItem(dlg, kEditResultsExport)));
            if (!chosen.empty()) setText(dlg, kEditResultsExport, chosen);
            return TRUE;
        }
        if (id == kBrowseNatronExe) {
            const std::wstring chosen = pickPython(dlg, L"Select Natron", windowText(GetDlgItem(dlg, kEditNatronExe)));
            if (!chosen.empty()) setText(dlg, kEditNatronExe, chosen);
            return TRUE;
        }
        if (id == IDOK) {
            const Form form = readForm(dlg);
            if (const std::wstring problem = explain(form); !problem.empty()) {
                showMessageBox(dlg, problem.c_str(), L"GenPulse settings", MB_OK | MB_ICONINFORMATION);
                return TRUE;
            }
            std::string error;
            if (!writeForm(form, error)) {
                const std::wstring wide = widen(error);
                showMessageBox(dlg, wide.c_str(), L"GenPulse settings", MB_OK | MB_ICONWARNING);
                return TRUE;
            }
            const std::wstring saved = restartHostSentence(form.language == "es");
            showMessageBox(dlg,
                        saved.c_str(),
                        L"GenPulse settings",
                        MB_OK | MB_ICONINFORMATION);
            EndDialog(dlg, IDOK);
            return TRUE;
        }
        if (id == IDCANCEL) {
            EndDialog(dlg, IDCANCEL);
            return TRUE;
        }
        break;
    }
    case WM_CLOSE:
        EndDialog(dlg, IDCANCEL);
        return TRUE;
    default:
        break;
    }
    return FALSE;
}

void addWord(std::vector<unsigned char>& buf, WORD value) {
    buf.push_back(static_cast<unsigned char>(value & 0xFF));
    buf.push_back(static_cast<unsigned char>((value >> 8) & 0xFF));
}

void addDword(std::vector<unsigned char>& buf, DWORD value) {
    addWord(buf, static_cast<WORD>(value & 0xFFFF));
    addWord(buf, static_cast<WORD>((value >> 16) & 0xFFFF));
}

void addShort(std::vector<unsigned char>& buf, short value) {
    addWord(buf, static_cast<WORD>(value));
}

void align(std::vector<unsigned char>& buf, size_t boundary) {
    while (buf.size() % boundary) buf.push_back(0);
}

void addWide(std::vector<unsigned char>& buf, const wchar_t* text) {
    align(buf, 2);
    for (const wchar_t* p = text; *p; ++p) addWord(buf, static_cast<WORD>(*p));
    addWord(buf, 0);
}

struct Item {
    short x, y, cx, cy;
    WORD id;
    WORD klass;
    const wchar_t* text;
    DWORD style;
};

void addItem(std::vector<unsigned char>& buf, const Item& item) {
    align(buf, 4);
    addDword(buf, item.style);
    addDword(buf, 0);
    addShort(buf, item.x);
    addShort(buf, item.y);
    addShort(buf, item.cx);
    addShort(buf, item.cy);
    addWord(buf, item.id);
    addWord(buf, 0xFFFF);
    addWord(buf, item.klass);
    addWide(buf, item.text);
    addWord(buf, 0);
}

std::vector<unsigned char> dialogTemplate() {
    const DWORD style = DS_SETFONT | DS_CENTER | WS_POPUP | WS_CAPTION | WS_SYSMENU |
                        WS_THICKFRAME | WS_MAXIMIZEBOX | WS_VSCROLL | WS_HSCROLL;
    const DWORD editStyle = WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL | ES_LEFT;
    const DWORD labelStyle = WS_CHILD | WS_VISIBLE | SS_LEFT;
    const DWORD buttonStyle = WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON;
    const Item items[] = {
        {8, 6, 328, 20, 1100, 0x0082, L"Choose the ComfyUI folder. The other boxes fill in on their own.", labelStyle},
        {8, 28, 328, 10, 1101, 0x0082, L"ComfyUI folder", labelStyle},
        {8, 40, 252, 14, kEditComfyDir, 0x0081, L"", editStyle},
        {266, 40, 70, 14, kBrowseComfyDir, 0x0080, L"Browse...", buttonStyle},
        {8, 60, 328, 10, 1102, 0x0082, L"ComfyUI Python", labelStyle},
        {8, 72, 252, 14, kEditComfyPython, 0x0081, L"", editStyle},
        {266, 72, 70, 14, kBrowseComfyPython, 0x0080, L"Browse...", buttonStyle},
        {8, 92, 328, 10, 1103, 0x0082, L"Address", labelStyle},
        {8, 104, 328, 14, kEditUrl, 0x0081, L"", editStyle},
        {8, 124, 328, 10, 1104, 0x0082, L"Extra options (optional)", labelStyle},
        {8, 136, 328, 14, kEditExtra, 0x0081, L"", editStyle},
        {8, 156, 328, 10, 1105, 0x0082, L"Bridge Python", labelStyle},
        {8, 168, 252, 14, kEditDaemonPython, 0x0081, L"", editStyle},
        {266, 168, 70, 14, kBrowseDaemonPython, 0x0080, L"Browse...", buttonStyle},
        {8, 188, 328, 10, 1106, 0x0082, L"Bridge folder", labelStyle},
        {8, 200, 252, 14, kEditDaemonSrc, 0x0081, L"", editStyle},
        {266, 200, 70, 14, kBrowseDaemonSrc, 0x0080, L"Browse...", buttonStyle},
        {8, 220, 328, 10, 1107, 0x0082, L"Save directory (if node parameter 'Save Path' is empty)", labelStyle},
        {8, 232, 252, 14, kEditResultsExport, 0x0081, L"", editStyle},
        {266, 232, 70, 14, kBrowseResultsExport, 0x0080, L"Browse...", buttonStyle},
        {8, 252, 110, 10, 1108, 0x0082, L"Keep input groups", labelStyle},
        {8, 264, 80, 14, kEditComfyInputKeep, 0x0081, L"25", editStyle},
        {124, 252, 110, 10, 1109, 0x0082, L"Keep output runs", labelStyle},
        {124, 264, 80, 14, kEditComfyOutputKeep, 0x0081, L"25", editStyle},
        {240, 252, 110, 10, 1112, 0x0082, L"Keep sessions", labelStyle},
        {240, 264, 80, 14, kEditSessionKeep, 0x0081, L"50", editStyle},
        {8, 284, 328, 10, 1110, 0x0082, L"Natron.exe (optional, auto Read after Save result)", labelStyle},
        {8, 296, 252, 14, kEditNatronExe, 0x0081, L"", editStyle},
        {266, 296, 70, 14, kBrowseNatronExe, 0x0080, L"Browse...", buttonStyle},
        {8, 316, 328, 10, 1111, 0x0082, L"Color space aliases - one per line:  name = alias, alias  (first match in Natron wins)", labelStyle},
        {8, 328, 328, 44, kEditColorAliases, 0x0081, L"",
         editStyle | ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN | WS_VSCROLL},
        {8, 380, 110, 10, 1113, 0x0082, L"Language", labelStyle},
        {8, 392, 110, 80, kLanguage, 0x0085, L"",
         WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST |
             CBS_OWNERDRAWFIXED | CBS_HASSTRINGS},
        {176, 416, 70, 16, IDOK, 0x0080, L"Save", buttonStyle | BS_DEFPUSHBUTTON},
        {258, 416, 70, 16, IDCANCEL, 0x0080, L"Cancel", buttonStyle},
    };

    std::vector<unsigned char> buf;
    addDword(buf, style);
    addDword(buf, 0);
    addWord(buf, static_cast<WORD>(sizeof items / sizeof items[0]));
    addShort(buf, 0);
    addShort(buf, 0);
    addShort(buf, kSettingsContentWidthDlg);
    addShort(buf, kSettingsContentHeightDlg);
    addWord(buf, 0);
    addWord(buf, 0);
    addWide(buf, L"GenPulse settings");
    addWord(buf, 9);
    addWide(buf, L"Segoe UI");
    for (const Item& item : items) addItem(buf, item);
    return buf;
}

} // namespace

bool editSettings(std::string& error) {
    error.clear();
    HRESULT com = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    const bool uninit = com == S_OK || com == S_FALSE;
    HWND owner = GetForegroundWindow();
    auto bytes = dialogTemplate();
    align(bytes, 4);
    SettingsWindowData data;
    HMODULE module = nullptr;
    HANDLE activation = INVALID_HANDLE_VALUE;
    ULONG_PTR activationCookie = 0;
    if (GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           reinterpret_cast<LPCWSTR>(&dialogProc), &module)) {
        ACTCTXW context{sizeof(context)};
        context.dwFlags = ACTCTX_FLAG_HMODULE_VALID | ACTCTX_FLAG_RESOURCE_NAME_VALID;
        context.hModule = module;
        context.lpResourceName = MAKEINTRESOURCEW(121);
        activation = CreateActCtxW(&context);
    }
    if (activation == INVALID_HANDLE_VALUE || !ActivateActCtx(activation, &activationCookie)) {
        OutputDebugStringW(L"GenPulse: could not activate native dialog styles.\n");
        activationCookie = 0;
    }
    const INT_PTR result = DialogBoxIndirectParamW(
        GetModuleHandleW(nullptr),
        reinterpret_cast<LPCDLGTEMPLATEW>(bytes.data()),
        owner,
        dialogProc,
        reinterpret_cast<LPARAM>(&data));
    if (activationCookie) DeactivateActCtx(0, activationCookie);
    if (activation != INVALID_HANDLE_VALUE) ReleaseActCtx(activation);
    if (uninit) CoUninitialize();
    if (result == -1) {
        error = "Could not open settings.";
        return false;
    }
    return result == IDOK;
}

} // namespace genpulse

#else

namespace genpulse {
bool editSettings(std::string& error) {
    error = "Settings are only available on Windows.";
    return false;
}
} // namespace genpulse

#endif
