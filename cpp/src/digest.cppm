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

// Streaming SHA-1: hashes the buffer directly in 64-byte blocks, so no padded
// copy of the whole file is allocated.  Indexing hashes ~865 MiB, and the
// previous version built a full copy per file, which dominated its runtime.
class Sha1 {
public:
    void update(const std::uint8_t* data, std::size_t size) {
        update(std::span<const std::uint8_t>(data, size));
    }

    void update(std::span<const std::uint8_t> data) {
        length_ += data.size();
        std::size_t offset = 0;

        if (buffer_used_ > 0) {
            const std::size_t take = std::min(64 - buffer_used_, data.size());
            std::memcpy(buffer_.data() + buffer_used_, data.data(), take);
            buffer_used_ += take;
            offset += take;
            if (buffer_used_ == 64) {
                compress(buffer_.data());
                buffer_used_ = 0;
            }
        }
        // whole blocks straight from the input
        for (; offset + 64 <= data.size(); offset += 64) {
            compress(data.data() + offset);
        }
        // tail
        if (offset < data.size()) {
            buffer_used_ = data.size() - offset;
            std::memcpy(buffer_.data(), data.data() + offset, buffer_used_);
        }
    }

    std::array<std::uint8_t, 20> finish() {
        const std::uint64_t bit_len = length_ * 8;

        std::uint8_t pad = 0x80;
        update(&pad, 1);
        std::uint8_t zero = 0;
        while (buffer_used_ != 56) update(&zero, 1);

        std::array<std::uint8_t, 8> length_bytes{};
        for (int i = 0; i < 8; ++i) {
            length_bytes[i] = static_cast<std::uint8_t>((bit_len >> (56 - i * 8)) & 0xff);
        }
        update(length_bytes.data(), length_bytes.size());

        std::array<std::uint8_t, 20> out{};
        for (std::size_t i = 0; i < 5; ++i) {
            out[i * 4 + 0] = static_cast<std::uint8_t>((h_[i] >> 24) & 0xff);
            out[i * 4 + 1] = static_cast<std::uint8_t>((h_[i] >> 16) & 0xff);
            out[i * 4 + 2] = static_cast<std::uint8_t>((h_[i] >> 8) & 0xff);
            out[i * 4 + 3] = static_cast<std::uint8_t>(h_[i] & 0xff);
        }
        return out;
    }

private:
    void compress(const std::uint8_t* block) {
        std::uint32_t w[80];
        for (int i = 0; i < 16; ++i) {
            const std::size_t at = static_cast<std::size_t>(i) * 4;
            w[i] = (static_cast<std::uint32_t>(block[at]) << 24)
                 | (static_cast<std::uint32_t>(block[at + 1]) << 16)
                 | (static_cast<std::uint32_t>(block[at + 2]) << 8)
                 | static_cast<std::uint32_t>(block[at + 3]);
        }
        for (int i = 16; i < 80; ++i) {
            w[i] = rotl(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
        }

        std::uint32_t a = h_[0], b = h_[1], c = h_[2], d = h_[3], e = h_[4];
        for (int i = 0; i < 80; ++i) {
            std::uint32_t f = 0, k = 0;
            if (i < 20) {
                f = (b & c) | ((~b) & d);
                k = 0x5a827999u;
            } else if (i < 40) {
                f = b ^ c ^ d;
                k = 0x6ed9eba1u;
            } else if (i < 60) {
                f = (b & c) | (b & d) | (c & d);
                k = 0x8f1bbcdcu;
            } else {
                f = b ^ c ^ d;
                k = 0xca62c1d6u;
            }
            const std::uint32_t temp = rotl(a, 5) + f + e + k + w[i];
            e = d;
            d = c;
            c = rotl(b, 30);
            b = a;
            a = temp;
        }
        h_[0] += a; h_[1] += b; h_[2] += c; h_[3] += d; h_[4] += e;
    }

    std::array<std::uint32_t, 5> h_ = {
        0x67452301u, 0xefcdab89u, 0x98badcfeu, 0x10325476u, 0xc3d2e1f0u,
    };
    std::array<std::uint8_t, 64> buffer_{};
    std::size_t buffer_used_ = 0;
    std::uint64_t length_ = 0;
};

inline std::array<std::uint8_t, 20> sha1(std::span<const std::uint8_t> data) {
    Sha1 hasher;
    hasher.update(data);
    return hasher.finish();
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

std::string sha1_hex_span(std::span<const std::uint8_t> data) {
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
