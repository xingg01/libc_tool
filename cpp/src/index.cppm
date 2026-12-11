export module libctool.index;

import std;
import libctool.digest;
import libctool.elf;
import libctool.json;

// Builds libc-database's index cache: one entry per `<id>.so`, plus the
// by_arch / by_build_id / by_sha1 / by_version / by_symbol_suffix maps the
// Python matcher queries.  Output is a single JSON document matching
// CACHE_SCHEMA_VERSION, and is byte-compatible with the previous Rust builder.
export namespace libctool::index {

struct Entry {
    std::string id;
    std::string path;
    std::optional<std::string> build_id;
    std::string sha1;
    std::string arch;
    std::optional<std::string> version;
    std::string info;
    std::optional<std::string> package_url;
    std::map<std::string, std::string> symbol_suffixes;
};

namespace detail {

std::optional<std::string> read_trimmed(const std::filesystem::path& path) {
    std::ifstream stream(path);
    if (!stream) return std::nullopt;
    std::string text((std::istreambuf_iterator<char>(stream)), std::istreambuf_iterator<char>());
    const auto first = text.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) return std::string{};
    const auto last = text.find_last_not_of(" \t\r\n");
    return text.substr(first, last - first + 1);
}

// "libc6_2.31-0ubuntu9_amd64.so" -> version "2.31", arch "amd64"
std::pair<std::optional<std::string>, std::optional<std::string>> parse_filename_id(
    std::string_view file_name) {
    std::string base{file_name};
    if (base.ends_with(".so")) base.resize(base.size() - 3);

    std::optional<std::string> version;
    if (const auto underscore = base.find('_'); underscore != std::string::npos) {
        std::string candidate;
        for (char ch : base.substr(underscore + 1)) {
            if (std::isdigit(static_cast<unsigned char>(ch)) || ch == '.') {
                candidate += ch;
            } else {
                break;
            }
        }
        const auto dots = std::count(candidate.begin(), candidate.end(), '.');
        if (dots >= 1 && !candidate.empty()
            && std::isdigit(static_cast<unsigned char>(candidate.front()))) {
            version = candidate;
        }
    }

    std::optional<std::string> arch;
    for (std::string_view name : {"amd64", "i386", "x32", "arm", "aarch64", "armhf", "armel"}) {
        if (base.ends_with(name) || base.ends_with(std::string(name) + "_2")) {
            arch = std::string(name);
            break;
        }
    }
    return {version, arch};
}

std::map<std::string, std::string> load_symbol_suffixes(
    const std::filesystem::path& symbols_path,
    const std::vector<std::string>& common_symbols) {
    std::map<std::string, std::string> result;
    std::ifstream stream(symbols_path);
    if (!stream) return result;

    std::set<std::string> remaining(common_symbols.begin(), common_symbols.end());
    std::string line;
    while (std::getline(stream, line)) {
        std::istringstream parts(line);
        std::string symbol, address;
        if (!(parts >> symbol >> address)) continue;
        if (!remaining.contains(symbol)) continue;
        std::string suffix = address.size() > 3
            ? address.substr(address.size() - 3)
            : address;
        std::ranges::transform(suffix, suffix.begin(),
                               [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
        result[symbol] = suffix;
        remaining.erase(symbol);
        if (remaining.empty()) break;
    }
    return result;
}

using VersionCountMap = std::map<std::string, std::vector<Entry>>;

}  // namespace detail

std::optional<Entry> build_entry(const std::filesystem::path& db_path,
                                 const std::string& so_file,
                                 const std::vector<std::string>& common_symbols) {
    const std::filesystem::path so_path = db_path / so_file;
    std::string entry_id{so_file};
    if (entry_id.ends_with(".so")) entry_id.resize(entry_id.size() - 3);

    Entry entry;
    entry.id = entry_id;
    entry.path = so_path.string();
    entry.info = detail::read_trimmed(db_path / (entry_id + ".info")).value_or("");
    if (auto url = detail::read_trimmed(db_path / (entry_id + ".url"));
        url && !url->empty()) {
        entry.package_url = *url;
    }
    entry.symbol_suffixes = detail::load_symbol_suffixes(
        db_path / (entry_id + ".symbols"), common_symbols);

    // Read the file once: parsing and hashing both need the bytes, and the
    // database is ~865 MiB, so a second read is a measurable cost.
    std::ifstream stream(so_path, std::ios::binary);
    if (!stream) return std::nullopt;
    // Reuse one buffer per worker: each libc is ~1-2 MiB and there are 686 of
    // them, so per-file allocation shows up in the profile.
    static thread_local std::vector<std::uint8_t> bytes;
    bytes.assign((std::istreambuf_iterator<char>(stream)), std::istreambuf_iterator<char>());

    const auto elf_info = elf::parse(bytes);
    auto [version, file_arch] = detail::parse_filename_id(so_file);
    entry.version = version;

    const std::string elf_arch = elf_info ? elf_info->arch : "unknown";
    entry.arch = (!elf_arch.empty() && elf_arch != "unknown")
        ? elf_arch
        : file_arch.value_or("unknown");

    entry.sha1 = digest::sha1_hex_span(bytes);
    if (elf_info) entry.build_id = elf_info->build_id;
    return entry;
}

std::string to_json(const Entry& entry) {
    std::string suffixes;
    for (const auto& [name, suffix] : entry.symbol_suffixes) {
        if (!suffixes.empty()) suffixes += ',';
        suffixes += std::format("{}:{}", json::quote(name), json::quote(suffix));
    }
    return std::format(
        R"({{"id":{},"path":{},"build_id":{},"sha1":{},"arch":{},"version":{},"info":{},"package_url":{},"symbol_suffixes":{{{}}}}})",
        json::quote(entry.id),
        json::quote(entry.path),
        json::optional(entry.build_id ? std::optional<std::string_view>(*entry.build_id) : std::nullopt),
        json::quote(entry.sha1),
        json::quote(entry.arch),
        json::optional(entry.version ? std::optional<std::string_view>(*entry.version) : std::nullopt),
        json::quote(entry.info),
        json::optional(entry.package_url ? std::optional<std::string_view>(*entry.package_url) : std::nullopt),
        suffixes);
}

// Version sort key: numeric component wise, so "2.9" < "2.10".
std::vector<unsigned> version_key(std::string_view version) {
    std::vector<unsigned> parts;
    std::size_t start = 0;
    while (start <= version.size()) {
        const std::size_t dot = version.find('.', start);
        const std::string_view piece = version.substr(
            start, dot == std::string_view::npos ? std::string_view::npos : dot - start);
        unsigned value = 0;
        for (char ch : piece) {
            if (!std::isdigit(static_cast<unsigned char>(ch))) { value = 0; break; }
            value = value * 10 + static_cast<unsigned>(ch - '0');
        }
        parts.push_back(value);
        if (dot == std::string_view::npos) break;
        start = dot + 1;
    }
    return parts;
}

std::string build(std::span<const std::filesystem::path> so_files,
                  std::uint32_t schema_version,
                  const std::vector<std::string>& common_symbols,
                  const std::filesystem::path& db_path) {
    // Each entry reads one file and hashes it; 686 libcs are ~865 MiB, so the
    // work is I/O and SHA-1 bound.  Fan out over the cores, then stitch the
    // results back in filename order so output stays deterministic.
    std::vector<std::optional<Entry>> slots(so_files.size());
    const unsigned hardware = std::max(1u, std::thread::hardware_concurrency());
    // Cap at the core count: the work is CPU bound (read + SHA-1 + parse) and
    // scales linearly, so an arbitrary low cap just leaves cores idle.
    const unsigned workers = std::clamp(hardware, 1u, 32u);
    std::atomic<std::size_t> next{0};

    auto worker = [&]() {
        for (;;) {
            const std::size_t index = next.fetch_add(1);
            if (index >= so_files.size()) return;
            slots[index] = build_entry(db_path, so_files[index].filename().string(),
                                       common_symbols);
        }
    };
    std::vector<std::jthread> pool;
    pool.reserve(workers);
    for (unsigned i = 0; i < workers; ++i) pool.emplace_back(worker);
    pool.clear();  // jthread destructor joins

    std::vector<Entry> entries;
    entries.reserve(so_files.size());
    for (auto& slot : slots) {
        if (slot) entries.push_back(std::move(*slot));
    }
    std::ranges::sort(entries, [](const Entry& left, const Entry& right) {
        return left.id < right.id;
    });

    std::map<std::string, std::size_t> by_id;
    std::map<std::string, std::vector<std::string>> by_arch, by_build_id,
        by_build_id_prefix, by_sha1, by_version;
    std::map<std::string, std::map<std::string, std::vector<std::string>>> by_version_arch,
        by_symbol_suffix;

    for (const auto& symbol : common_symbols) by_symbol_suffix[symbol];

    for (std::size_t index = 0; index < entries.size(); ++index) {
        const Entry& entry = entries[index];
        by_id[entry.id] = index;
        by_arch[entry.arch].push_back(entry.id);
        by_sha1[entry.sha1].push_back(entry.id);
        if (entry.build_id) {
            by_build_id[*entry.build_id].push_back(entry.id);
            by_build_id_prefix[entry.build_id->substr(0, 16)].push_back(entry.id);
        }
        if (entry.version) {
            by_version[*entry.version].push_back(entry.id);
            by_version_arch[*entry.version][entry.arch].push_back(entry.id);
        }
        for (const auto& [symbol, suffix] : entry.symbol_suffixes) {
            by_symbol_suffix[symbol][suffix].push_back(entry.id);
        }
    }

    std::vector<std::string> versions_sorted;
    versions_sorted.reserve(by_version.size());
    for (const auto& [version, _ids] : by_version) versions_sorted.push_back(version);
    std::ranges::sort(versions_sorted, [](const std::string& left, const std::string& right) {
        return version_key(left) < version_key(right);
    });

    std::string entry_json;
    for (const auto& entry : entries) {
        if (!entry_json.empty()) entry_json += ',';
        entry_json += to_json(entry);
    }

    std::string id_json;
    for (const auto& [id, index] : by_id) {
        if (!id_json.empty()) id_json += ',';
        id_json += std::format("{}:{}", json::quote(id), index);
    }

    return std::format(
        R"({{"schema_version":{},"by_id":{{{}}},"by_arch":{},"by_build_id":{},"by_build_id_prefix":{},"by_sha1":{},"by_version":{},"by_version_arch":{},"by_symbol_suffix":{},"versions_sorted":{},"entries":[{}]}})",
        schema_version,
        id_json,
        json::map_of_arrays(by_arch),
        json::map_of_arrays(by_build_id),
        json::map_of_arrays(by_build_id_prefix),
        json::map_of_arrays(by_sha1),
        json::map_of_arrays(by_version),
        json::nested_map_of_arrays(by_version_arch),
        json::nested_map_of_arrays(by_symbol_suffix),
        json::array(versions_sorted),
        entry_json);
}

}  // namespace libctool::index
