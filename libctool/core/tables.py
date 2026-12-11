"""libctool: core / tables."""

import re


COMMON_LIBC_SYMBOLS = [
    '__libc_start_main',
    'system',
    'puts',
    'printf',
    '__isoc99_scanf',
    'read',
    'write',
    'open',
    'execve',
]

MATCH_TYPE_RANK = {
    'exact_sha1': 50,
    'exact': 40,
    'symbol_address': 30,
    'partial': 20,
    'version': 10,
}

UBUNTU_GLIBC_MAP = {
    "16.04": "2.23", "16.10": "2.24", "17.04": "2.25", "17.10": "2.26",
    "18.04": "2.27", "18.10": "2.28", "19.04": "2.29", "19.10": "2.30",
    "20.04": "2.31", "20.10": "2.32", "21.04": "2.33", "21.10": "2.34",
    "22.04": "2.35", "22.10": "2.36", "23.04": "2.37", "23.10": "2.38",
    "24.04": "2.39", "24.10": "2.40", "25.04": "2.41", "25.10": "2.42",
    "26.04": "2.43",
}

UBUNTU_CODENAME_MAP = {
    "16.04": "xenial", "16.10": "yakkety", "17.04": "zesty", "17.10": "artful",
    "18.04": "bionic", "18.10": "cosmic", "19.04": "disco", "19.10": "eoan",
    "20.04": "focal", "20.10": "groovy", "21.04": "hirsute", "21.10": "impish",
    "22.04": "jammy", "22.10": "kinetic", "23.04": "lunar", "23.10": "mantic",
    "24.04": "noble", "24.10": "oracular", "25.04": "plucky", "25.10": "questing",
    "26.04": "resolute", "26.10": "stonking",
}

DEBIAN_GLIBC_MAP = {
    "6": "2.11",
    "7": "2.13",
    "8": "2.19",
    "9": "2.24",
    "10": "2.28",
    "11": "2.31",
    "12": "2.36",
    "13": "2.41",
}

DEBIAN_CODENAME_MAP = {
    "6": "squeeze",
    "7": "wheezy",
    "8": "jessie",
    "9": "stretch",
    "10": "buster",
    "11": "bullseye",
    "12": "bookworm",
    "13": "trixie",
    "14": "forky",
    "squeeze": "squeeze",
    "wheezy": "wheezy",
    "jessie": "jessie",
    "stretch": "stretch",
    "buster": "buster",
    "bullseye": "bullseye",
    "bookworm": "bookworm",
    "trixie": "trixie",
    "forky": "forky",
    "sid": "sid",
    "unstable": "sid",
    "testing": "testing",
}

DEBIAN_CODENAME_SEARCH_ORDER = [
    "trixie",
    "bookworm",
    "bullseye",
    "buster",
    "stretch",
    "jessie",
    "wheezy",
    "squeeze",
    "forky",
    "sid",
    "testing",
]

DEBIAN_GCC_RELEASE_MAP = {
    "14.2.0": "13",
    "12.2.0": "12",
    "10.2.1": "11",
    "10.2.0": "11",
    "8.3.0": "10",
    "6.3.0": "9",
    "4.9.2": "8",
    "4.8.4": "8",
    "4.7.2": "7",
    "4.4.7": "7",
}

SONAME_PACKAGE_HINTS = {
    "libgcc_s.so.1": ["libgcc1", "libgcc-s1"],
    "libstdc++.so.6": ["libstdc++6"],
    "libseccomp.so.2": ["libseccomp2"],
}

ABI_VERSION_PREFIXES_BY_SONAME = {
    "libstdc++.so.6": ("GLIBCXX_", "CXXABI_"),
    "libgcc_s.so.1": ("GCC_",),
}

ABI_VERSION_TOKEN_RE = re.compile(
    r'\b(?:GLIBCXX|CXXABI|GCC)_[0-9][A-Za-z0-9_.]*\b'
    r'|\bGLIBC_(?:[0-9][A-Za-z0-9_.]*|ABI_[A-Za-z0-9_]+)\b'
)

GLIBC_RUNTIME_PREFIXES = ('GLIBC_',)
