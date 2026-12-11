export module libctool.packages;

import std;
import libctool.json;

// Debian/Ubuntu `Packages` parsing and candidate URL filtering.
// The Rust core printed one JSON object per matching package; keeping that
// contract means the Python side needs no changes.
export namespace libctool::packages {

using Entry = std::map<std::string, std::string>;

// Debian control format: `Key: value`, continuations start with whitespace,
// entries separated by a blank line.
std::vector<Entry> parse_control(std::string_view text) {
    std::vector<Entry> entries;
    Entry entry;
    std::string current_key;

    std::size_t start = 0;
    while (start <= text.size()) {
        std::size_t end = text.find('\n', start);
        if (end == std::string_view::npos) end = text.size();
        std::string_view line = text.substr(start, end - start);
        if (!line.empty() && line.back() == '\r') line.remove_suffix(1);
        start = end + 1;

        if (line.empty()) {
            if (!entry.empty()) {
                entries.push_back(std::move(entry));
                entry = Entry{};
                current_key.clear();
            }
            if (end == text.size()) break;
            continue;
        }
        if (line.front() == ' ' || line.front() == '\t') {
            if (!current_key.empty()) {
                std::string_view trimmed = line;
                while (!trimmed.empty() && (trimmed.front() == ' ' || trimmed.front() == '\t')) {
                    trimmed.remove_prefix(1);
                }
                std::string& value = entry[current_key];
                if (!value.empty()) value += '\n';
                value += std::string(trimmed);
            }
            continue;
        }
        const std::size_t colon = line.find(':');
        if (colon == std::string_view::npos) continue;
        std::string key{line.substr(0, colon)};
        const auto first = key.find_first_not_of(" \t");
        const auto last = key.find_last_not_of(" \t");
        key = first == std::string::npos ? std::string{} : key.substr(first, last - first + 1);

        std::string_view value = line.substr(colon + 1);
        while (!value.empty() && (value.front() == ' ' || value.front() == '\t')) {
            value.remove_prefix(1);
        }
        while (!value.empty() && (value.back() == ' ' || value.back() == '\t')) {
            value.remove_suffix(1);
        }
        entry[key] = std::string(value);
        current_key = std::move(key);
    }
    if (!entry.empty()) entries.push_back(std::move(entry));
    return entries;
}

struct Request {
    std::string repo_root;
    std::string arch;
    std::vector<std::string> package_names;
    std::optional<std::string> version;
    std::optional<std::string> filename;
};

std::string basename_of(std::string_view path) {
    const auto slash = path.find_last_of('/');
    return std::string(slash == std::string_view::npos ? path : path.substr(slash + 1));
}

// Emits one JSON object per matching package, best rank first, deduplicated
// by URL.  Mirrors the Rust `filter-package-urls` output exactly.
std::vector<std::string> filter(const Request& request, std::string_view index_text) {
    struct Match {
        std::size_t package_rank;
        int arch_score;
        Entry entry;
    };
    std::vector<Match> matches;

    for (auto& entry : parse_control(index_text)) {
        auto package = entry.find("Package");
        if (package == entry.end()) continue;
        const auto order = std::ranges::find(request.package_names, package->second);
        if (order == request.package_names.end()) continue;

        auto arch = entry.find("Architecture");
        if (arch == entry.end()) continue;
        if (arch->second != request.arch && arch->second != "all") continue;

        if (request.version && entry["Version"] != *request.version) continue;

        auto filename = entry.find("Filename");
        if (filename == entry.end()) continue;
        if (request.filename && basename_of(filename->second) != *request.filename) continue;

        matches.push_back(Match{
            static_cast<std::size_t>(std::distance(request.package_names.begin(), order)),
            arch->second == request.arch ? 0 : 1,
            std::move(entry),
        });
    }

    std::ranges::stable_sort(matches, [](const Match& left, const Match& right) {
        if (left.package_rank != right.package_rank) return left.package_rank < right.package_rank;
        return left.arch_score < right.arch_score;
    });

    std::string root{request.repo_root};
    while (!root.empty() && root.back() == '/') root.pop_back();

    std::vector<std::string> lines;
    std::set<std::string> seen;
    for (auto& match : matches) {
        std::string path = match.entry["Filename"];
        while (!path.empty() && path.front() == '/') path.erase(path.begin());
        const std::string url = root + "/" + path;
        if (!seen.insert(url).second) continue;
        lines.push_back(std::format(
            R"({{"package_url":{},"package_name":{},"package_version":{},"package_arch":{},"package_filename":{},"package_sha256":{},"package_size":{}}})",
            json::quote(url),
            json::quote(match.entry["Package"]),
            json::quote(match.entry["Version"]),
            json::quote(match.entry["Architecture"]),
            json::quote(basename_of(path)),
            json::quote(match.entry["SHA256"]),
            json::quote(match.entry["Size"])));
    }
    return lines;
}

}  // namespace libctool::packages
