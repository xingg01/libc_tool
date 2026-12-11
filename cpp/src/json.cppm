export module libctool.json;

import std;

// Minimal JSON writer.  The core only ever emits JSON (never parses it), and
// the Python side reads it with json.loads, so escaping rules must match
// RFC 8259 exactly.
export namespace libctool::json {

std::string escape(std::string_view value) {
    std::string out;
    out.reserve(value.size() + 8);
    for (unsigned char ch : value) {
        switch (ch) {
            case '"':  out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n";  break;
            case '\r': out += "\\r";  break;
            case '\t': out += "\\t";  break;
            default:
                if (ch < 0x20) {
                    out += std::format("\\u{:04x}", ch);
                } else {
                    out += static_cast<char>(ch);
                }
        }
    }
    return out;
}

std::string quote(std::string_view value) {
    return std::format("\"{}\"", escape(value));
}

std::string optional(std::optional<std::string_view> value) {
    return value.has_value() ? quote(*value) : std::string{"null"};
}

template <typename Range>
std::string array(const Range& values) {
    std::string out{"["};
    bool first = true;
    for (const auto& value : values) {
        if (!first) out += ',';
        first = false;
        out += quote(value);
    }
    out += ']';
    return out;
}

template <typename Map>
std::string map_of_arrays(const Map& map) {
    std::string out{"{"};
    bool first = true;
    for (const auto& [key, values] : map) {
        if (!first) out += ',';
        first = false;
        out += std::format("{}:{}", quote(key), array(values));
    }
    out += '}';
    return out;
}

template <typename Map>
std::string nested_map_of_arrays(const Map& map) {
    std::string out{"{"};
    bool first = true;
    for (const auto& [key, inner] : map) {
        if (!first) out += ',';
        first = false;
        out += std::format("{}:{}", quote(key), map_of_arrays(inner));
    }
    out += '}';
    return out;
}

}  // namespace libctool::json
