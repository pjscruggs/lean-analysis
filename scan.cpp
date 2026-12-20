/// @file scan.cpp
/// Read indexed Lean source bytes and write imports, fingerprint counts and file-pair scores.
#include <algorithm>
#include <cctype>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>
using namespace std;

/// Zero-based position of a source file in scan.tsv.
using FileId = uint32_t;

/// Encoded word, punctuation mark or string literal.
using Token = uint32_t;

/// Mixed rolling hash of a token window.
using Fingerprint = uint64_t;

/// Two packed file IDs, with the smaller ID in the high bits.
using PairKey = uint64_t;

constexpr size_t SPAN = 51;             ///< Tokens per rolling hash.
constexpr size_t RANGE = 27;            ///< Consecutive hashes per minimum.
constexpr uint64_t FACTOR = 1000000007; ///< Multiplier for the rolling polynomial.

/// One distinct fingerprint in a canonical file.
struct Mark {
    Fingerprint hash; ///< Selected window hash.
    FileId id;        ///< File containing the window.
};

/// Counts for one unordered pair of files.
struct Edge {
    uint32_t votes = 0;    ///< Shared fingerprints present in at most 12 files.
    uint32_t specific = 0; ///< Shared fingerprints present in at most three files.
};

/// Per-file counts in manifest order, including duplicate files.
struct File {
    char release;          ///< Manifest group, N, A or D.
    FileId canonical;      ///< First file with this digest in the same release.
    size_t total = 0;      ///< Distinct fingerprints before the frequency filter.
    size_t rare = 0;       ///< Distinct fingerprints retained after filtering.
};

/// Decode one UTF-8 code point at a byte offset and store its byte width in size.
/// @throws logic_error if the sequence extends past the end of the line.
int code_point(string_view line, size_t offset, size_t &size) {
    unsigned char c = line[offset];
    if (c < 128) {
        size = 1;
        return c;
    }
    size = c < 224 ? 2 : c < 240 ? 3 : 4;
    int value = c & (127 >> size);
    if (offset + size > line.size())
        throw logic_error("Truncated UTF-8 sequence");
    for (size_t k = 1; k < size; k++)
        value = value * 64 + (line[offset + k] & 63);
    return value;
}

/// Test the scanner's non-ASCII word ranges, excluding multiplication and division signs.
bool unicode_word_char(int ch) {
    return (ch >= 192 && ch < 8192 && ch != 215 && ch != 247) ||
           (ch >= 0x2070 && ch <= 0x209f) || (ch >= 0x2100 && ch < 0x2150) || ch >= 0x2c00;
}

/// Return whether a code point can start or continue a word token.
bool word_char(int ch) {
    if (ch < 128)
        return isalnum(ch) || ch == '_' || ch == '\'';
    return unicode_word_char(ch);
}

/// Encode a fixed vocabulary of syntax and tactics, mapping other words to token 1.
Token word_token(string_view word) {
    if (word.size() < 2 || word.size() > 13)
        return 1;
    static const unordered_set<string_view> fixed = {
        "by",          "let",     "letI",     "fun",           "match",    "with",
        "do",          "where",   "if",       "then",          "else",     "have",
        "show",        "calc",    "at",       "def",           "theorem",  "lemma",
        "inductive",   "class",   "abbrev",   "structure",     "instance", "simp",
        "rw",          "apply",   "cases",    "obtain",        "exact",    "rfl",
        "constructor", "intro",   "using",    "refine",        "simpa",    "inferInstance",
        "ext",         "change",  "suffices", "rcases",        "rintro",   "congr",
        "only",        "from",    "private",  "noncomputable", "variable", "set_option",
        "example",     "deriving"};
    if (!fixed.contains(word))
        return 1;
    Token k = 0;
    for (auto c : word)
        k = k * 29 + c;
    return 0x200000 + (k % 500000000);
}

/// Hash a digit-led word using signed bytes regardless of the platform's char type.
Token number_token(string_view word) {
    Token k = 0;
    for (auto c : word)
        k = k * 31 + static_cast<int8_t>(c);
    return 0x40000000 + (k & 0xfffffff);
}

/// Consume one word or punctuation mark from the start of a nonempty line.
Token read_token(string_view &line) {
    size_t width;
    int first = code_point(line, 0, width);
    if (!word_char(first)) {
        line.remove_prefix(width);
        return 3 + first;
    }
    size_t end = width;
    while (end < line.size() && word_char(code_point(line, end, width)))
        end += width;
    auto word = line.substr(0, end);
    line.remove_prefix(end);
    if ('0' <= first && first <= '9')
        return number_token(word);
    return word_token(word);
}

/// Consume the opening quote through the next unescaped quote or the end of the line.
void skip_string(string_view &line) {
    size_t i = 1;
    while (i < line.size()) {
        char c = line[i++];
        if (c == '\\')
            i++;
        else if (c == '"')
            break;
    }
    line.remove_prefix(min(i, line.size()));
}

/// Tokenization state shared by the lines of one source file.
struct Code {
    vector<Token> tokens; ///< Encoded tokens in source order.
    int depth = 0;        ///< Number of nested block comments still open.

    /// Append a line's tokens, skipping whitespace, line comments and nested block comments.
    void parse(string_view line) {
        while (!line.empty()) {
            if (line.starts_with("/-")) {
                depth++;
                line.remove_prefix(2);
            } else if (depth) {
                if (line.starts_with("-/")) {
                    depth--;
                    line.remove_prefix(2);
                } else {
                    line.remove_prefix(1);
                }
            } else if (static_cast<unsigned char>(line.front()) <= 32) {
                line.remove_prefix(1);
            } else if (line.starts_with("--")) {
                break;
            } else if (line.front() == '"') {
                tokens.push_back(2);
                skip_string(line);
            } else {
                tokens.push_back(read_token(line));
            }
        }
    }
};

/// Consume one physical line, stripping indentation, a final CR and leading modifiers.
string_view next_line(string_view &remaining) {
    auto end = remaining.find('\n');
    auto line = remaining.substr(0, end);
    remaining.remove_prefix(end == string_view::npos ? remaining.size() : end + 1);
    if (line.ends_with('\r'))
        line.remove_suffix(1);
    auto start = line.find_first_not_of(" \t");
    if (start == string_view::npos)
        return {};
    line.remove_prefix(start);
    for (string_view modifier : {"public ", "private ", "meta "})
        if (line.starts_with(modifier))
            line.remove_prefix(modifier.size());
    return line;
}

/// Return whether a setup command is excluded from the token stream.
bool setup_line(string_view line) {
    return line.starts_with("namespace ") || line.starts_with("open ") ||
           line.starts_with("section ") || line.starts_with("end ") ||
           line.starts_with("set_option ");
}

/// Write the first module name following an import with its file ID and one-based line.
void write_import(ostream &out, FileId id, size_t number, string_view line) {
    line.remove_prefix(7);
    auto start = line.find_first_not_of(" \t");
    if (start == string_view::npos)
        return;
    line.remove_prefix(start);
    out << id << '\t' << number << '\t' << line.substr(0, line.find_first_of(" \t")) << '\n';
}

/// Record import targets in source order and return the file's remaining tokens.
vector<Token> tokenize(FileId id, string_view source, ostream &imports) {
    Code code;
    size_t number = 0;
    while (!source.empty()) {
        ++number;
        auto line = next_line(source);
        if (!code.depth && line.starts_with("import "))
            write_import(imports, id, number, line);
        else if (!setup_line(line))
            code.parse(line);
    }
    return std::move(code.tokens);
}

/// Mix the bits of a rolling hash before comparing overlapping windows.
Fingerprint spread(uint64_t x) {
    x ^= x >> 32;
    x *= 0xd6e8feb86659fd93ULL;
    x ^= x >> 32;
    x *= 0xd6e8feb86659fd93ULL;
    return x ^ (x >> 32);
}

/// Calculate the outgoing token's coefficient modulo 2^64.
constexpr uint64_t outgoing_factor() {
    uint64_t power = 1;
    for (size_t k = 0; k < SPAN; k++)
        power *= FACTOR;
    return power;
}

/// Candidate minima ordered by hash, paired with their final token positions.
using Minima = deque<pair<Fingerprint, size_t>>;

/// Expire old hashes and retain the rightmost minimum of the current range.
Fingerprint update_minimum(Minima &mins, Fingerprint hash, size_t position) {
    while (!mins.empty() && mins.front().second + RANGE <= position)
        mins.pop_front();
    while (!mins.empty() && mins.back().first >= hash)
        mins.pop_back();
    mins.emplace_back(hash, position);
    return mins.front().first;
}

/// Return distinct minimum hashes from all complete ranges of token windows.
vector<Fingerprint> select_fingerprints(const vector<Token> &tokens) {
    vector<Fingerprint> selected;
    if (tokens.size() < SPAN + RANGE - 1)
        return selected;
    Minima mins;
    uint64_t hash = 0;
    for (size_t j = 0; j < tokens.size(); j++) {
        hash = hash * FACTOR + tokens[j];
        if (j < SPAN - 1)
            continue;
        if (j >= SPAN)
            hash -= outgoing_factor() * tokens[j - SPAN];
        auto minimum = update_minimum(mins, spread(hash), j);
        if (j >= SPAN + RANGE - 2 && (selected.empty() || selected.back() != minimum))
            selected.push_back(minimum);
    }
    sort(selected.begin(), selected.end());
    selected.erase(unique(selected.begin(), selected.end()), selected.end());
    return selected;
}

/// Metadata for the next slice of release.bin, decoded from a row of scan.tsv.
struct Source {
    FileId id;     ///< Sequential ID assigned by capture.py.
    char release;  ///< Release used to scope duplicate detection.
    size_t bytes;  ///< Number of source bytes to read.
    string digest; ///< SHA-256 of the source bytes.
};

/// Parse the four tab-separated fields of a manifest row after the header.
Source parse_source(string row) {
    if (row.ends_with('\r'))
        row.pop_back();
    stringstream fields(std::move(row));
    string field[4];
    for (auto &value : field)
        getline(fields, value, '\t');
    return {static_cast<FileId>(stoul(field[0])), field[1].at(0), stoul(field[2]), field[3]};
}

/// Collect per-file frequencies and shared fingerprints across the archive manifest.
struct Scan {
    vector<File> files;                 ///< One record per input file, indexed by ID.
    vector<Mark> marks;                 ///< Distinct fingerprints per canonical file.
    unordered_map<PairKey, Edge> edges; ///< Accumulated counts for each candidate pair.

    /// Read scan.tsv and release.bin in lockstep and fingerprint the first copy per release.
    void read_files() {
        ifstream index("scan.tsv"), raw("release.bin", ios::binary);
        ofstream imports("imports.tsv", ios::binary);
        if (!index || !raw || !imports)
            throw runtime_error("Failed opening scan files");
        string row;
        getline(index, row);
        unordered_map<string, FileId> seen;
        imports << "id\tline\timport\n";
        marks.reserve(38000000);
        while (getline(index, row)) {
            auto [id, release, bytes, digest] = parse_source(std::move(row));
            if (id != files.size())
                throw logic_error("Inconsistent file index");
            string payload(bytes, 0);
            raw.read(payload.data(), payload.size());
            if (!raw.good())
                throw runtime_error("Truncated input");
            auto [it, fresh] = seen.emplace(string(1, release) + digest, id);
            files.push_back({release, it->second});
            auto tokens = tokenize(id, payload, imports);
            if (fresh) {
                auto selected = select_fingerprints(tokens);
                for (auto hash : selected)
                    marks.push_back({hash, id});
                files.back().total = selected.size();
            }
        }
        imports.close();
        if (!imports)
            throw runtime_error("Could not write imports.tsv");
        cerr << files.size() << " files " << marks.size() << " anchors" << endl;
    }

    /// Count a shared fingerprint once per eligible pair in the half-open range [begin, end).
    /// Release A permits pairs within the release because it contains both comparison trees.
    void count_pairs(size_t begin, size_t end) {
        for (size_t i = begin; i < end; i++) {
            auto a = marks[i].id;
            files[a].rare++;
            for (size_t j = i + 1; j < end; j++) {
                auto b = marks[j].id;
                if (files[a].release == files[b].release && files[a].release != 'A')
                    continue;
                auto &edge = edges[(PairKey(min(a, b)) << 32) | max(a, b)];
                edge.votes++;
                edge.specific += end - begin <= 3;
            }
        }
    }

    /// Group equal hashes across canonical files and count those occurring at most 12 times.
    void compare() {
        sort(marks.begin(), marks.end(),
             [](Mark a, Mark b) { return a.hash < b.hash; });
        for (size_t begin = 0, end; begin < marks.size(); begin = end) {
            end = begin + 1;
            while (end < marks.size() && marks[end].hash == marks[begin].hash)
                end++;
            if (end - begin <= 12)
                count_pairs(begin, end);
        }
    }

    /// Write each file's canonical ID and counts in manifest order.
    void write_counts() const {
        ofstream out("fingerprints.tsv", ios::binary);
        out << "id\tcanonical\ttotal\trare\n";
        for (size_t i = 0; i < files.size(); i++) {
            const auto &file = files[i];
            out << i << '\t' << file.canonical << '\t' << file.total << '\t' << file.rare << '\n';
        }
        out.close();
        if (!out)
            throw runtime_error("Could not write fingerprints.tsv");
    }

    /// Write pairs sharing at least two retained fingerprints, sorted by their file IDs.
    void write_pairs() const {
        ofstream out("pairs.tsv", ios::binary);
        out << "left\tright\tshared\tspecific\n";
        vector<PairKey> keys;
        for (const auto &[key, edge] : edges)
            if (edge.votes >= 2)
                keys.push_back(key);
        sort(keys.begin(), keys.end());
        for (auto key : keys) {
            const auto &edge = edges.at(key);
            out << (key >> 32) << '\t' << FileId(key) << '\t' << edge.votes << '\t'
                << edge.specific << '\n';
        }
        out.close();
        if (!out)
            throw runtime_error("Could not write pairs.tsv");
        cerr << keys.size() << " pairs" << endl;
    }
};

/// Build the three scanner tables in the working directory prepared by capture.py.
int main() {
    ios::sync_with_stdio(false);
    Scan scan;
    scan.read_files();
    scan.compare();
    scan.write_counts();
    scan.write_pairs();
}
