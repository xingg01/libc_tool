export module libctool.abi;

import std;

// Extraction of ABI version tokens (GLIBCXX_3.4.29, GCC_4.2.0, GLIBC_2.34,
// GLIBC_ABI_DT_RELR) from a text blob such as `objdump -T` or `readelf -V`.
// Tokens come back in version order so callers can take the maximum.
export namespace libctool::abi {

inline bool is_token_char(unsigned char ch) {
    return std::isalnum(ch) || ch == '_' || ch == '.';
}

bool has_valid_suffix(std::string_view token, std::string_view prefix) {
    std::string_view suffix = token.substr(prefix.size());
    if (suffix.empty()) return false;
    if (prefix == "GLIBC_" && suffix.starts_with("ABI_")) {
        // GLIBC_ABI_<something> is accepted when followed by an identifier char
        suffix.remove_prefix(4);
        if (suffix.empty()) return false;
        return std::isalnum(static_cast<unsigned char>(suffix[0])) || suffix[0] == '_';
    }
    // otherwise the version must start with a digit, so GLIBC_2 not GLIBC_foo
    return std::isdigit(static_cast<unsigned char>(suffix[0])) != 0;
}

// Sort key: splits the token into alternating text/number runs; numbers are
// compared numerically (zero padded so string compare is correct).
std::vector<std::pair<int, std::string>> sort_key(std::string_view token) {
    std::vector<std::pair<int, std::string>> parts;
    std::string current;
    std::optional<bool> current_digit;
    auto flush = [&](bool digit) {
        if (digit) {
            std::string normalized = current;
            const auto first = normalized.find_first_not_of('0');
            if (first == std::string::npos) {
                normalized = "0";
            } else {
                normalized.erase(0, first);
            }
            // right-align to 20 chars so lexical compare matches numeric order
            parts.emplace_back(0, std::string(20 - std::min<std::size_t>(20, normalized.size()), '0')
                                      + normalized.substr(0, 20));
        } else {
            parts.emplace_back(1, current);
        }
        current.clear();
    };
    for (char ch : token) {
        const bool digit = std::isdigit(static_cast<unsigned char>(ch)) != 0;
        if (current_digit && *current_digit != digit) flush(*current_digit);
        current += ch;
        current_digit = digit;
    }
    if (current_digit) flush(*current_digit);
    return parts;
}

std::vector<std::string> extract_tokens(std::string_view text,
                                       const std::vector<std::string>& prefixes) {
    static constexpr std::array<std::string_view, 4> all_prefixes = {
        "GLIBCXX_", "CXXABI_", "GCC_", "GLIBC_",
    };
    std::vector<std::string_view> active;
    if (prefixes.empty()) {
        active.assign(all_prefixes.begin(), all_prefixes.end());
    } else {
        for (const auto& prefix : prefixes) active.push_back(prefix);
    }

    std::vector<std::string> result;
    std::set<std::string> seen;
    std::size_t i = 0;
    while (i < text.size()) {
        // longest prefix that matches here
        std::optional<std::string_view> hit;
        for (auto prefix : active) {
            if (text.substr(i).starts_with(prefix)) {
                if (!hit || prefix.size() > hit->size()) hit = prefix;
            }
        }
        if (!hit) {
            ++i;
            continue;
        }
        // a token must start at a boundary, so xGLIBC_2.1 is not a token
        if (i > 0 && is_token_char(static_cast<unsigned char>(text[i - 1]))) {
            ++i;
            continue;
        }
        std::size_t end = i + hit->size();
        while (end < text.size() && is_token_char(static_cast<unsigned char>(text[end]))) ++end;
        const std::string token(text.substr(i, end - i));
        if (has_valid_suffix(token, *hit) && seen.insert(token).second) {
            result.push_back(token);
        }
        i = end > i ? end : i + 1;
    }

    std::ranges::sort(result, [](const std::string& left, const std::string& right) {
        return sort_key(left) < sort_key(right);
    });
    return result;
}

}  // namespace libctool::abi
