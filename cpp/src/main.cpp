// libc_tool_core — native core for libctool.
//
// Built with mcpp (C++23 modules).  Replaces the Rust implementation; the
// command surface and JSON output are unchanged so the Python side needs no
// changes.
import std;
import libctool.cli;

int main(int argc, char* argv[]) {
    std::vector<std::string> args;
    args.reserve(static_cast<std::size_t>(std::max(0, argc - 1)));
    for (int i = 1; i < argc; ++i) args.emplace_back(argv[i]);
    return libctool::cli::run(args);
}
