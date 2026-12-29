"""
Builds the question-and-answer bank of the Illuminated Book from the owner's files.

Usage: python3 scripts/build-qa-bank.py <folder>
The folder holds:
  quran/*.txt   question banks ("س1: … / ج1: …" or "121. س: … / ج: …") and the Quran information sheet
  fiqh/NN.txt   the seven parts of «الأسئلة والأجوبة الفقهية» (catdoc -d utf-8 -w NN.doc)
  fiqh/shamila.txt  `pdftotext -layout` of the first part of the fiqh question bank (a table)

Output (public/data/qa): index.json holds every question with its source and chapter, and
a-<n>.json files hold the answers, so the app searches the small list and opens one answers file.
"""
import collections, glob, hashlib, json, os, re, sys

SRC = sys.argv[1]
OUT = "public/data/qa"
CHUNK_BYTES = 350_000

MARKS = re.compile("[\u064B-\u065F\u0670\u06D6-\u06ED\u0640\uFEFF]")
def normalize(text):
    text = MARKS.sub("", text)
    text = re.sub("[أإآٱ]", "ا", text).replace("ة", "ه")
    text = re.sub("[ىئ]", "ي", text).replace("ؤ", "و")
    return re.sub(r"\s+", " ", re.sub("[^\u0621-\u064A0-9\\s]", " ", text)).strip()

SOURCES = [
    ("quran-qa", "بنك الأسئلة والأجوبة في القرآن الكريم والتفسير"),
    ("quran-info", "الموسوعة الشاملة في معلومات وعلوم القرآن الكريم"),
    ("fiqh-qa", "الموسوعة الشاملة في الفقه والشريعة الإسلامية"),
    ("salman", "الأسئلة والأجوبة الفقهية المقرونة بالأدلة الشرعية — عبد العزيز السلمان"),
]
items = []  # (source index, section, question, answer)

RULE = re.compile(r"^\s*[-=]{8,}\s*$")
Q_LINE = re.compile(r"^\s*(?:س\s*\d+\s*[:：]|\d+\s*[.\-]\s*س\s*[:：])\s*(.*)$")
A_LINE = re.compile(r"^\s*ج\s*\d*\s*[:：]\s*(.*)$")
RANGE = re.compile(r"\s*\(\s*\d+\s*[-–]\s*\d+\s*\)\s*$")
ORDINAL = re.compile(r"^(?:القسم|الباب|الفصل|الجزء)?\s*(?:ال)?(?:أول|اول|ثاني|ثالث|رابع|خامس|سادس|سابع|ثامن|تاسع|عاشر|حادي عشر|ثاني عشر)[اًىةي]*\s*(?:عشر)?\s*[:：]\s*")

def section_title(line):
    return ORDINAL.sub("", RANGE.sub("", line.strip())).strip(" :-")

def parse_bank(path, source):
    lines = open(path, encoding="utf-8").read().split("\n")
    section, question, answer, mode, after_rule, in_title = "", None, None, None, False, False
    def flush():
        nonlocal question, answer
        if question and answer:
            items.append((source, section, " ".join(question.split()), "\n".join(l.strip() for l in answer.strip().split("\n"))))
        question = answer = None
    for at, line in enumerate(lines):
        if RULE.match(line):
            if line.strip().startswith("="): in_title = not in_title
            after_rule, mode = True, None
            continue
        after_rule = after_rule or (at + 1 < len(lines) and bool(RULE.match(lines[at + 1])) and not lines[at + 1].strip().startswith("="))
        q, a = Q_LINE.match(line), A_LINE.match(line)
        if q:
            flush(); question, mode = q.group(1), "q"
        elif a and question is not None:
            answer, mode = a.group(1), "a"
        elif not line.strip():
            mode = None if mode == "q" else mode
            if mode == "a": flush(); mode = None
        elif after_rule and not in_title and mode is None:
            flush(); section = section_title(line)
        elif mode == "q": question += " " + line.strip()
        elif mode == "a": answer += "\n" + line.strip()
        after_rule = False
    flush()

def parse_info(path, source):
    """The information sheet: every bullet is one entry under its heading."""
    lines = open(path, encoding="utf-8").read().split("\n")
    section, sub, in_title = "", "", False
    for line in lines:
        if RULE.match(line):
            if line.strip().startswith("="): in_title = not in_title
            continue
        text = line.strip()
        if not text or in_title: continue
        bullet = re.match(r"^(?:\*|-|\d+\.)\s+(.*)$", text)
        if not bullet:
            section, sub = section_title(text), ""
            continue
        body = bullet.group(1).strip()
        if body.endswith(":"):
            sub = body.strip(" :"); continue
        # Word-count "symmetries" are popular but do not hold when counted; the app answers counts itself.
        if re.search(r"ذُ?كرت كلمة .* مرة", body): continue
        head = body.split(":")[0] if ":" in body and len(body.split(":")[0]) <= 70 else body
        where = " — ".join(p for p in (section, sub) if p)
        items.append((source, where, re.sub(r'["«»]', "", head).strip(), body))

PROPHET = re.compile(r"(النبي|رسول الله|رسوله|نبينا|نبيه|محمد|المصطفى)\s*$")

def clean_line(line):
    """catdoc turns the book's verse brackets and its ﷺ / رضي الله عنه signs into a bare "("."""
    out, open_verse, i = [], False, 0
    while i < len(line):
        ch = line[i]
        if ch != "(":
            out.append(ch); i += 1; continue
        nxt = line[i + 1] if i + 1 < len(line) else ""
        if open_verse:
            out.append("﴾"); open_verse = False
        elif re.match("[\u0621-\u064A]", nxt):
            rest = line[i + 1:]
            close, paren = rest.find("("), rest.find(")")
            if paren != -1 and (close == -1 or paren < close): out.append("(")
            elif close != -1: out.append("﴿"); open_verse = True
        elif PROPHET.search("".join(out)):
            out.append(" ﷺ")
        i += 1
    return re.sub(r" +", " ", "".join(out)).replace(" :", ":").replace(" ،", "،")

def clean_salman(text):
    text = re.sub(r"- PAGE\s+\d+ -", "", text)
    return "\n".join(clean_line(line) for line in text.split("\n"))

HEADING = re.compile(r"^\s*(?:\(\s*\d+\s*\)|\d+\s*[-–])\s*(\S.{2,120})$")
SALMAN_Q = re.compile(r"^\s*س\s*\d+\s*[:：]\s*(.+)$")

def parse_salman(path, source, part):
    lines = clean_salman(open(path, encoding="utf-8", errors="ignore").read()).split("\n")
    section, question, answer = "", None, None
    def flush():
        nonlocal question, answer
        if question and answer and answer.strip():
            body = re.sub(r"\n{3,}", "\n\n", "\n".join(l.strip() for l in answer.strip().split("\n")))
            items.append((source, f"الجزء {part}" + (f" — {section}" if section else ""), " ".join(question.split()), body))
        question = answer = None
    for line in lines:
        if re.match(r"^\s*(الفهرس|فهرس|المحتويات)", line) and question is None and len(items) > 0: break
        q = SALMAN_Q.match(line)
        if q:
            flush(); question = q.group(1); continue
        a = A_LINE.match(line)
        if a and question is not None and answer is None:
            answer = a.group(1); continue
        head = HEADING.match(line)
        if head and len(line.strip()) < 110 and not line.strip().endswith((".", "،")) and "\t" not in line:
            flush(); section = head.group(1).strip(" .:"); continue
        if re.search(r"\t\d+\s*$", line):  # a line of the table of contents
            flush(); continue
        if answer is not None: answer += "\n" + line
        elif question is not None: question += " " + line.strip()
    flush()

def parse_table(path, source, vocabulary):
    """pdftotext keeps the table's columns left to right: answer, question, number."""
    def fix_word(word):
        # The "لا" / "لأ" ligatures come out reversed ("ال" / "أل"); keep the spelling the other books use most.
        word = word.replace("هللا", "الله").replace("هلل", "لله").replace("اإل", "الإ").replace("األ", "الأ").replace("اآل", "الآ")
        word = re.sub("^([وفبكل]?)اال", r"\1الا", word)
        spots = [m.start() for m in re.finditer("[اأإآ]ل", word)]
        best, best_count = word, vocabulary.get(normalize(word), 0)
        for mask in range(1, 1 << len(spots)):
            chars = list(word)
            for bit, at in enumerate(spots):
                if mask >> bit & 1: chars[at], chars[at + 1] = "ل", chars[at]
            candidate = "".join(chars)
            count = vocabulary.get(normalize(candidate), 0)
            if count > best_count: best, best_count = candidate, count
        if not best_count:
            # Unknown either way: inside a word (not the article at its start) it is the ligature.
            best = re.sub("(?<=[\u0621-\u064A]{3})ال(?=[\u0621-\u064A])", "لا", word)
        return best
    def fix(text):
        text = MARKS.sub("", text)
        text = " ".join(re.sub(r"[\u0621-\u064A]+", lambda m: fix_word(m.group(0)), w) for w in text.split())
        return re.sub(r"\s+([،؛:.])(?=\S)", r"\1 ", re.sub(r"\s+([،؛:.])(?=\s|$)", r"\1", text)).replace("« :", ": «").replace("«:", ": «")
    section, rows, current = "", [], None
    for raw in open(path, encoding="utf-8").read().split("\n"):
        line = re.sub("[\u202a-\u202e\u200e\u200f]", "", raw).replace("\f", "")
        if not line.strip() or "Page " in line or "السؤال" in line and "اإلجابة" in line: continue
        segments = [(m.start(), m.group(0).strip()) for m in re.finditer(r"\S(?:.*?\S)??(?=\s{2,}|$)", line)]
        if len(segments) == 1 and re.match(r"^الباب \S+\s*:", segments[0][1]) and len(segments[0][1]) < 90:
            section, current = section_title(fix(segments[0][1])), None
            continue
        number = segments[-1][1] if re.fullmatch(r"\d{1,3}", segments[-1][1]) else None
        if number:
            current = {"q": "", "a": ""}; rows.append((section, current)); segments = segments[:-1]
        if current is None: continue
        for at, text in segments:
            key = "q" if (number and (at, text) == segments[-1]) or (not number and at >= QUESTION_COLUMN) else "a"
            current[key] += " " + text
    for section, row in rows:
        q, a = fix(row["q"]), fix(row["a"])
        # A row the table did not come out of whole (columns mixed, letters torn apart) is left out.
        torn = re.search(r"(?:^| )[\u0621-\u0647\u0649\u064A](?: |$)", f"{q} {a}".replace(" و ", " "))
        if q and a and q.endswith("؟") and not torn: items.append((source, section, q, a))

# Where the question column begins on a line that continues a row.
QUESTION_COLUMN = 100

# ---- read everything ----
for path in sorted(glob.glob(f"{SRC}/quran/*.txt"), key=lambda p: (len(p), p)):
    head = open(path, encoding="utf-8").read(600)
    if "معلومات وعلوم القرآن" in head: parse_info(path, 1)
    else: parse_bank(path, 2 if "الفقه والشريعة" in head else 0)
for part, path in enumerate(sorted(glob.glob(f"{SRC}/fiqh/0?.txt")), 1):
    parse_salman(path, 3, ["الأول", "الثاني", "الثالث", "الرابع", "الخامس", "السادس", "السابع"][part - 1])
vocabulary = collections.Counter()
for _, section, q, a in items:
    vocabulary.update(normalize(f"{q} {a}").split(" "))
if os.path.exists(f"{SRC}/fiqh/shamila.txt"): parse_table(f"{SRC}/fiqh/shamila.txt", 2, vocabulary)

# ---- one entry per question ----
seen, unique = set(), []
for source, section, q, a in items:
    key = (source if source != 1 else -1, normalize(q))
    if len(normalize(q)) < 3 or key in seen: continue
    seen.add(key); unique.append((source, section, q, a))
unique.sort(key=lambda item: item[0])

os.makedirs(OUT, exist_ok=True)
for old in glob.glob(f"{OUT}/a-*.json"): os.remove(old)
sections, questions, meta, chunk, chunks, size = [], [], [], [], 0, 0
for source, section, q, a in unique:
    if section not in sections: sections.append(section)
    weight = len(a.encode("utf-8"))
    if chunk and size + weight > CHUNK_BYTES:
        json.dump(chunk, open(f"{OUT}/a-{chunks}.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        chunks, chunk, size = chunks + 1, [], 0
    questions.append(q); meta.append([source, sections.index(section), chunks, len(chunk)])
    chunk.append(a); size += weight
if chunk:
    json.dump(chunk, open(f"{OUT}/a-{chunks}.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":")); chunks += 1
json.dump({"s": [title for _, title in SOURCES], "t": sections, "q": questions, "m": meta},
          open(f"{OUT}/index.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print(len(unique), "questions;", chunks, "answer files;", collections.Counter(item[0] for item in unique))
