export module libctool.elf;

import std;
import libctool.digest;
import libctool.json;

// Minimal ELF reader: enough for libc-database indexing and the fast-path
// metadata the tool needs (build id, arch, DT_NEEDED, .dynamic, debug sections).
// Everything is bounds-checked; a truncated or non-ELF file yields nullopt
// rather than an exception.
export namespace libctool::elf {

struct Section {
    std::uint32_t name_offset = 0;
    std::uint32_t type = 0;
    std::uint64_t offset = 0;
    std::uint64_t size = 0;
    std::uint32_t link = 0;
    std::uint64_t entsize = 0;
};

struct Info {
    std::optional<std::string> build_id;
    std::string arch{"unknown"};
    bool has_dynamic = false;
    bool has_debug = false;
    std::vector<std::string> needed;
};

namespace detail {

constexpr std::size_t align4(std::size_t value) { return (value + 3) & ~std::size_t{3}; }

std::optional<std::uint16_t> read_u16(std::span<const std::uint8_t> data, std::size_t at, bool le) {
    if (at + 2 > data.size()) return std::nullopt;
    if (le) {
        return static_cast<std::uint16_t>(data[at] | (data[at + 1] << 8));
    }
    return static_cast<std::uint16_t>((data[at] << 8) | data[at + 1]);
}

std::optional<std::uint32_t> read_u32(std::span<const std::uint8_t> data, std::size_t at, bool le) {
    if (at + 4 > data.size()) return std::nullopt;
    std::uint32_t value = 0;
    if (le) {
        for (int i = 3; i >= 0; --i) value = (value << 8) | data[at + static_cast<std::size_t>(i)];
    } else {
        for (int i = 0; i < 4; ++i) value = (value << 8) | data[at + static_cast<std::size_t>(i)];
    }
    return value;
}

std::optional<std::uint64_t> read_u64(std::span<const std::uint8_t> data, std::size_t at, bool le) {
    if (at + 8 > data.size()) return std::nullopt;
    std::uint64_t value = 0;
    if (le) {
        for (int i = 7; i >= 0; --i) value = (value << 8) | data[at + static_cast<std::size_t>(i)];
    } else {
        for (int i = 0; i < 8; ++i) value = (value << 8) | data[at + static_cast<std::size_t>(i)];
    }
    return value;
}

std::optional<std::string> cstr_at(std::span<const std::uint8_t> data, std::size_t offset) {
    if (offset >= data.size()) return std::nullopt;
    std::size_t end = offset;
    while (end < data.size() && data[end] != 0) ++end;
    return std::string(reinterpret_cast<const char*>(data.data() + offset), end - offset);
}

std::string_view machine_to_arch(std::uint16_t machine, std::uint8_t elf_class) {
    switch (machine) {
        case 3:   return "i386";
        case 40:  return "arm";
        case 183: return "aarch64";
        case 62:  return elf_class == 1 ? "x32" : "amd64";
        default:  return "unknown";
    }
}

std::optional<std::string> parse_note_build_id(std::span<const std::uint8_t> notes, bool le) {
    std::size_t offset = 0;
    while (offset + 12 <= notes.size()) {
        auto namesz = read_u32(notes, offset, le);
        auto descsz = read_u32(notes, offset + 4, le);
        auto type = read_u32(notes, offset + 8, le);
        if (!namesz || !descsz || !type) return std::nullopt;
        offset += 12;

        const std::size_t name_end = offset + *namesz;
        if (name_end > notes.size()) return std::nullopt;
        // The name field is NUL-padded to 4 bytes; compare the bytes, not a
        // string_view (which would stop at the NUL and never equal "GNU\0").
        const std::span<const std::uint8_t> name = notes.subspan(offset, *namesz);
        offset = align4(name_end);

        const std::size_t desc_end = offset + *descsz;
        if (desc_end > notes.size()) return std::nullopt;
        const auto desc = notes.subspan(offset, *descsz);
        offset = align4(desc_end);

        // NT_GNU_BUILD_ID == 3, owned by "GNU" (namesz may include the NUL)
        static constexpr std::array<std::uint8_t, 3> gnu = {'G', 'N', 'U'};
        const bool is_gnu = name.size() >= gnu.size()
            && std::equal(gnu.begin(), gnu.end(), name.begin());
        if (*type == 3 && is_gnu) {
            return digest::hex(desc);
        }
    }
    return std::nullopt;
}

}  // namespace detail

std::vector<Section> parse_sections(std::span<const std::uint8_t> data,
                                   std::uint8_t elf_class, bool le) {
    std::uint64_t shoff = 0;
    std::uint16_t shentsize = 0;
    std::uint16_t shnum = 0;
    if (elf_class == 1) {
        shoff = detail::read_u32(data, 32, le).value_or(0);
        shentsize = detail::read_u16(data, 46, le).value_or(0);
        shnum = detail::read_u16(data, 48, le).value_or(0);
    } else {
        shoff = detail::read_u64(data, 40, le).value_or(0);
        shentsize = detail::read_u16(data, 58, le).value_or(0);
        shnum = detail::read_u16(data, 60, le).value_or(0);
    }
    if (shoff == 0 || shentsize == 0 || shnum == 0) return {};

    std::vector<Section> sections;
    sections.reserve(shnum);
    for (std::uint16_t index = 0; index < shnum; ++index) {
        const std::uint64_t base = shoff + static_cast<std::uint64_t>(index) * shentsize;
        if (base + shentsize > data.size()) break;
        const auto at = static_cast<std::size_t>(base);

        Section section;
        section.name_offset = detail::read_u32(data, at, le).value_or(0);
        section.type = detail::read_u32(data, at + 4, le).value_or(0);
        if (elf_class == 1) {
            section.offset = detail::read_u32(data, at + 16, le).value_or(0);
            section.size = detail::read_u32(data, at + 20, le).value_or(0);
            section.link = detail::read_u32(data, at + 24, le).value_or(0);
            section.entsize = detail::read_u32(data, at + 36, le).value_or(0);
        } else {
            section.offset = detail::read_u64(data, at + 24, le).value_or(0);
            section.size = detail::read_u64(data, at + 32, le).value_or(0);
            section.link = detail::read_u32(data, at + 40, le).value_or(0);
            section.entsize = detail::read_u64(data, at + 56, le).value_or(0);
        }
        sections.push_back(section);
    }
    return sections;
}

std::vector<std::string> parse_needed(std::span<const std::uint8_t> data,
                                      const std::vector<Section>& sections,
                                      const Section& section,
                                      std::uint8_t elf_class, bool le) {
    if (section.link >= sections.size()) return {};
    const auto& strtab = sections[section.link];
    if (section.offset + section.size > data.size()) return {};
    if (strtab.offset + strtab.size > data.size()) return {};

    const auto dynamic_data = data.subspan(section.offset, section.size);
    const auto strtab_data = data.subspan(strtab.offset, strtab.size);
    const std::size_t entry_size = section.entsize != 0
        ? static_cast<std::size_t>(section.entsize)
        : (elf_class == 1 ? 8u : 16u);

    std::vector<std::string> needed;
    for (std::size_t offset = 0; offset + entry_size <= dynamic_data.size();
         offset += entry_size) {
        const std::int64_t tag = elf_class == 1
            ? static_cast<std::int64_t>(detail::read_u32(dynamic_data, offset, le).value_or(0))
            : static_cast<std::int64_t>(detail::read_u64(dynamic_data, offset, le).value_or(0));
        if (tag == 0) break;  // DT_NULL
        if (tag != 1) continue;  // DT_NEEDED
        const std::uint64_t value = elf_class == 1
            ? detail::read_u32(dynamic_data, offset + 4, le).value_or(0)
            : detail::read_u64(dynamic_data, offset + 8, le).value_or(0);
        if (auto name = detail::cstr_at(strtab_data, static_cast<std::size_t>(value))) {
            if (!name->empty()
                && std::ranges::find(needed, *name) == needed.end()) {
                needed.push_back(*name);
            }
        }
    }
    return needed;
}

std::optional<Info> parse(std::span<const std::uint8_t> buffer) {
    if (buffer.size() < 64) return std::nullopt;
    if (buffer[0] != 0x7f || buffer[1] != 'E' || buffer[2] != 'L' || buffer[3] != 'F') {
        return std::nullopt;
    }

    const std::span<const std::uint8_t> data = buffer;
    const std::uint8_t elf_class = buffer[4];
    bool le = false;
    if (buffer[5] == 1) {
        le = true;
    } else if (buffer[5] == 2) {
        le = false;
    } else {
        return std::nullopt;
    }

    Info info;
    const std::uint16_t machine = detail::read_u16(data, 18, le).value_or(0);
    info.arch = std::string(detail::machine_to_arch(machine, elf_class));

    const auto sections = parse_sections(data, elf_class, le);
    const std::uint16_t shstrndx = elf_class == 1
        ? detail::read_u16(data, 50, le).value_or(0)
        : detail::read_u16(data, 62, le).value_or(0);

    std::optional<std::span<const std::uint8_t>> shstr;
    if (shstrndx < sections.size()) {
        const auto& strtab = sections[shstrndx];
        if (strtab.offset + strtab.size <= data.size()) {
            shstr = data.subspan(strtab.offset, strtab.size);
        }
    }

    for (const auto& section : sections) {
        std::string name;
        if (shstr) {
            name = detail::cstr_at(*shstr, section.name_offset).value_or("");
        }
        // SHT_DYNAMIC == 6
        if (section.type == 6 || name == ".dynamic") {
            info.has_dynamic = true;
            for (auto& item : parse_needed(data, sections, section, elf_class, le)) {
                if (std::ranges::find(info.needed, item) == info.needed.end()) {
                    info.needed.push_back(std::move(item));
                }
            }
        }
        if (name == ".debug_info" || name == ".symtab") info.has_debug = true;
        // SHT_NOTE == 7
        if (!info.build_id && section.type == 7
            && section.offset + section.size <= data.size()) {
            info.build_id = detail::parse_note_build_id(
                data.subspan(section.offset, section.size), le);
        }
    }

    std::uint64_t phoff = 0;
    std::uint16_t phentsize = 0;
    std::uint16_t phnum = 0;
    if (elf_class == 1) {
        phoff = detail::read_u32(data, 28, le).value_or(0);
        phentsize = detail::read_u16(data, 42, le).value_or(0);
        phnum = detail::read_u16(data, 44, le).value_or(0);
    } else {
        phoff = detail::read_u64(data, 32, le).value_or(0);
        phentsize = detail::read_u16(data, 54, le).value_or(0);
        phnum = detail::read_u16(data, 56, le).value_or(0);
    }
    for (std::uint16_t index = 0; index < phnum; ++index) {
        const std::uint64_t base = phoff + static_cast<std::uint64_t>(index) * phentsize;
        if (base + phentsize > data.size()) break;
        const auto at = static_cast<std::size_t>(base);
        const std::uint32_t p_type = detail::read_u32(data, at, le).value_or(0);
        if (p_type == 2) info.has_dynamic = true;  // PT_DYNAMIC
        if (!info.build_id && p_type == 4) {       // PT_NOTE
            std::uint64_t offset = 0, filesz = 0;
            if (elf_class == 1) {
                offset = detail::read_u32(data, at + 4, le).value_or(0);
                filesz = detail::read_u32(data, at + 16, le).value_or(0);
            } else {
                offset = detail::read_u64(data, at + 8, le).value_or(0);
                filesz = detail::read_u64(data, at + 32, le).value_or(0);
            }
            if (offset + filesz <= data.size()) {
                info.build_id = detail::parse_note_build_id(
                    data.subspan(offset, filesz), le);
            }
        }
    }

    return info;
}

// Reads the file once and parses it; callers that also need the bytes (the
// index builder hashes the same file) read it themselves and call parse().
std::optional<Info> parse_file(const std::filesystem::path& path) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) return std::nullopt;
    std::vector<std::uint8_t> buffer(
        (std::istreambuf_iterator<char>(stream)), std::istreambuf_iterator<char>());
    return parse(buffer);
}

std::string to_json(const std::optional<Info>& info) {
    if (!info) {
        return R"({"build_id":null,"arch":"unknown","has_dynamic":false,"has_debug":false,"needed":[]})";
    }
    return std::format(
        R"({{"build_id":{},"arch":{},"has_dynamic":{},"has_debug":{},"needed":{}}})",
        json::optional(info->build_id ? std::optional<std::string_view>(*info->build_id)
                                      : std::nullopt),
        json::quote(info->arch),
        info->has_dynamic ? "true" : "false",
        info->has_debug ? "true" : "false",
        json::array(info->needed));
}

}  // namespace libctool::elf
