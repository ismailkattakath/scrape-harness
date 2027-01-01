"""Shell-command segmentation for the harness guards. Stdlib only.

Why a scanner, not a parser (rejected options): stdlib shlex splits words but cannot see
`$( )`, backticks, `&&`/`||` or here-docs as structure; bashlex and tree-sitter-bash parse
real bash but are third-party installs, and a guard that runs as `python3 -I` before any
install must stay stdlib-only. Weakest assumption: masking quotes plus a break set catches
the forms an agent writes; here-docs stay unparsed, as before.

ONE SOURCE, TWO COPIES: this file ships byte-identical in plugins/apify-harness/hooks/ and
plugins/scrape-harness/hooks/ (each plugin installs alone, so neither can import the other's);
skills' `plugin-lib-parity` check (source: kattakath/plugin-lib) fails if they differ. Edit both, or neither.

A segment is the text between two breaks, found on a QUOTE-MASKED copy of the command (a `;`
inside real quotes is not a separator) and sliced from the real text, so every rule still sees
what is written. Masking follows the shell's own quoting:
  - outside quotes, a backslash escapes the next character: `\\"` and `\\'` are literal
    characters, NOT quotes (the bypass this fixes: `echo \\"; curl https://api… \\"` used to
    read as one quoted `echo` segment, while the shell runs the curl);
  - '...' has no escapes; $'...' honours backslash escapes; "..." honours \\" and \\\\;
  - an unclosed quote runs to the end (the shell refuses such a line anyway).

Two break sets, because the guards use a segment in opposite directions:
  COMMAND_BREAK  the shell's list and pipeline operators (`;` `&&` `||` `|` `&` newline, not
                 the `&` of a redirect). apify-harness blocks when an HTTP client and the API host
                 share a segment, so a BIGGER segment is stricter: `curl $(echo https://api…)`
                 must stay one segment.
  NESTED_BREAK   also `(` `)` and a backtick, and every `&`. scrape-harness excuses a networked
                 command only when an offline flag shares its segment, so a SMALLER segment is
                 stricter: `$(<cli> crawl) --dry-run` must not be excused.
A single union set would loosen apify; a single minimal set would loosen scrape.

MASKING IS A SWITCH for the same reason. apify-harness masks (mask=True): its rules look INSIDE
quotes on their own (HTTP_CLIENT accepts a quote or separator before the client), so masking only
stops `echo "a; b"` from splitting. scrape-harness does not (mask=False): its offline-flag excuse
must not reach across a quoted script, `bash -c 'x; <cli> fetch-ads; echo --dry-run'`, where the
`;` IS a separator for the inner shell. Unmasked, a `;` inside quotes still breaks, which can only
make that check stricter.
"""
import re

COMMAND_BREAK = re.compile(r"\|\|?|&&|(?<![<>])&(?![>&])|;|\n")
NESTED_BREAK = re.compile(r"[;&|\n()`]")


def mask_quotes(cmd: str) -> str:
    """`cmd` with every quoted span and every backslash-escaped character replaced by `_`, same
    length, so positions are kept."""
    out = list(cmd)
    i, n = 0, len(cmd)

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            out[k] = "_"

    while i < n:
        c = cmd[i]
        if c == "\\":
            blank(i, i + 2)
            i += 2
        elif c == "'" and i > 0 and cmd[i - 1] == "$":  # $'...': ANSI-C, escapes count
            j = i + 1
            while j < n and cmd[j] != "'":
                j += 2 if cmd[j] == "\\" else 1
            blank(i, j + 1)
            i = j + 1
        elif c == "'":
            j = cmd.find("'", i + 1)
            j = n - 1 if j < 0 else j
            blank(i, j + 1)
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and cmd[j] != '"':
                j += 2 if cmd[j] == "\\" else 1
            blank(i, j + 1)
            i = j + 1
        else:
            i += 1
    return "".join(out)


def segment_span(cmd: str, at: int, brk: re.Pattern, mask: bool = True) -> tuple[int, int]:
    """(start, end) of the segment of `cmd` holding position `at`, under break set `brk`; breaks inside
    quotes are ignored only when `mask`."""
    masked = mask_quotes(cmd) if mask else cmd
    start = max((b.end() for b in brk.finditer(masked, 0, at)), default=0)
    nxt = brk.search(masked, at)
    return start, nxt.start() if nxt else len(cmd)


def segment(cmd: str, at: int, brk: re.Pattern, mask: bool = True) -> str:
    """The segment of `cmd` holding position `at`, under break set `brk`. Text-only: what a script,
    alias, function, variable or xargs runs is invisible here."""
    a, b = segment_span(cmd, at, brk, mask)
    return cmd[a:b]


def _self_test() -> int:
    def seg(cmd, needle, brk, mask=True):
        return segment(cmd, cmd.index(needle), brk, mask)
    cases = [
        ("escaped dquote is not a quote", seg('echo \\"; curl X \\"', "curl", COMMAND_BREAK), ' curl X \\"'),
        ("escaped squote is not a quote", seg("echo \\'; curl X \\'", "curl", COMMAND_BREAK), " curl X \\'"),
        ("real quotes hide a ;", seg('echo "a; curl X"', "curl", COMMAND_BREAK), 'echo "a; curl X"'),
        ("\\\" inside dquotes stays quoted", seg('echo "a\\"; curl X"', "curl", COMMAND_BREAK), 'echo "a\\"; curl X"'),
        ("$'..' honours \\'", seg("echo $'a\\'; curl X'", "curl", COMMAND_BREAK), "echo $'a\\'; curl X'"),
        ("plain '..' has no escapes", seg("echo 'a\\'; curl X", "curl", COMMAND_BREAK), " curl X"),
        ("redirect & is not a break", seg("curl -o f 2>&1 X", "X", COMMAND_BREAK), "curl -o f 2>&1 X"),
        ("COMMAND keeps $( ) together", seg("curl $(echo X)", "X", COMMAND_BREAK), "curl $(echo X)"),
        ("NESTED splits at $(", seg("$(w crawl) --dry-run", "crawl", NESTED_BREAK), "w crawl"),
        ("&& and || break", seg("a && curl X || b", "curl", COMMAND_BREAK), " curl X "),
        ("mask=False: a ; in a bash -c script breaks",
         seg("bash -c 'x; w fetch; echo --dry-run'", "fetch", NESTED_BREAK, mask=False), " w fetch"),
        ("unclosed quote runs to the end", seg('echo "a; curl X', "curl", COMMAND_BREAK), 'echo "a; curl X'),
    ]
    bad = 0
    for label, got, want in cases:
        ok = got == want
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f" (want {want!r})"))
    print(f"shellseg self-test: {len(cases) - bad}/{len(cases)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(_self_test())
