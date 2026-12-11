export module libctool.digest;

import std;

// SHA-1, needed for libc-database index ids (libc-database names files by the
// sha1 of their bytes).  Implemented here rather than pulled from a package so
// the core stays dependency-free.
export namespace libctool::digest {

constexpr std::array<std::uint32_t, 4> K = {0x5a827999u, 0x6ed9eba1u, 0x8f1bbcdcu, 0xca62c1d6u};

inline std::uint32_t rotl(std::uint32_t value, int bits) {
    return (value << bits) | (value >> (32 - bits));
}

inline std::array<std::uint8_t, 20> sha1(std::span<const std::uint8_t> data) {
    std::array<std::uint32_t, 5> h = {
        0x67452301u, 0xefcdab89u, 0x98badcfeu, 0x10325476u, 0xc3d2e1f0u,
    };

    const std::uint64_t bit_len = static_cast<std::uint64_t>(data.size()) * 8;
    std::vector<std::uint8_t> message(data.begin(), data.end());
    message.push_back(0x80);
    while (message.size() % 64 != 56) message.push_back(0);
    for (int shift = 56; shift >= 0; shift -= 8) {
        message.push_back(static_cast<std::uint8_t>((bit_len >> shift) & 0xff));
    }

    for (std::size_t base = 0; base < message.size(); base += 64) {
        std::array<std::uint32_t, 80> w{};
        for (int i = 0; i < 16; ++i) {
            const std::size_t at = base + static_cast<std::size_t>(i) * 4;
            w[i] = (static_cast<std::uint32_t>(message[at]) << 24)
                 | (static_cast<std::uint32_t>(message[at + 1]) << 16)
                 | (static_cast<std::uint32_t>(message[at + 2]) << 8)
                 | static_cast<std::uint32_t>(message[at + 3]);
        }
        for (int i = 16; i < 80; ++i) {
            w[i] = rotl(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
        }

        std::uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4];
        for (int i = 0; i < 80; ++i) {
            std::uint32_t f = 0;
            int k_index = 0;
            if (i < 20) {
                f = (b & c) | ((~b) & d);
                k_index = 0;
            } else if (i < 40) {
                f = b ^ c ^ d;
                k_index = 1;
            } else if (i < 60) {
                f = (b & c) | (b & d) | (c & d);
                k_index = 2;
            } else {
                f = b ^ c ^ d;
                k_index = 3;
            }
            const std::uint32_t temp = rotl(a, 5) + f + e + K[k_index] + w[i];
            e = d;
            d = c;
            c = rotl(b, 30);
            b = a;
            a = temp;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e;
    }

    std::array<std::uint8_t, 20> out{};
    for (std::size_t i = 0; i < 5; ++i) {
        out[i * 4 + 0] = static_cast<std::uint8_t>((h[i] >> 24) & 0xff);
        out[i * 4 + 1] = static_cast<std::uint8_t>((h[i] >> 16) & 0xff);
        out[i * 4 + 2] = static_cast<std::uint8_t>((h[i] >> 8) & 0xff);
        out[i * 4 + 3] = static_cast<std::uint8_t>(h[i] & 0xff);
    }
    return out;
}

std::string hex(std::span<const std::uint8_t> bytes) {
    static constexpr char digits[] = "0123456789abcdef";
    std::string out;
    out.reserve(bytes.size() * 2);
    for (std::uint8_t byte : bytes) {
        out += digits[byte >> 4];
        out += digits[byte & 0x0f];
    }
    return out;
}

inline std::string sha1_hex(std::span<const std::uint8_t> data) {
    return hex(sha1(data));
}

std::optional<std::string> sha1_hex_file(const std::filesystem::path& path) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) return std::nullopt;
    std::vector<std::uint8_t> data(
        (std::istreambuf_iterator<char>(stream)), std::istreambuf_iterator<char>());
    return sha1_hex(data);
}

}  // namespace libctool::digest
