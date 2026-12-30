"""
Builds the question-and-answer bank of the Illuminated Book from the owner's files.

Usage: python3 scripts/build-qa-bank.py <folder>
The folder holds:
  quran/*.txt   question banks ("س1: … / ج1: …" or "121. س: … / ج: …") and the Quran information sheet
  fiqh/NN.txt   the seven parts of «الأسئلة والأجوبة الفقهية» (catdoc -d utf-8 -w NN.doc)
  books/shamila.txt  the first part of the fiqh question bank ("N. السؤال: … / الإجابة: …")
  books/ten.txt      «موسوعة المسابقات» ("س N : … / ج N : …" under subject headings)
  books/kuwait.txt   part one of the Kuwaiti fiqh encyclopedia (machine-read prose, footnotes under a rule)
  books/history.txt  the history encyclopedia, tesseract pages separated by form feeds;
  books/history-digits.txt  another reading of it whose numbers came out better

Prose books become passages under their headings, found by the heading and by the passage's
telling words ("k" in the index). Quoted verses are replaced by the bundled Quran text.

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
    ("contest", "موسوعة المسابقات: عشرة آلاف سؤال وجواب"),
    ("kuwait", "الموسوعة الفقهية الكويتية — الجزء الأول (نص مقروء آليًا)"),
    ("history", "الموسوعة الميسرة في التاريخ الإسلامي — تقديم د. راغب السرجاني (نص مقروء آليًا، تُراجع أرقامه)"),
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

PROSE = (5, 6)   # books of running text, cut into passages
FIQH = [2, 3, 5]  # sources that give rulings
PASSAGE = 1800
PAGE = re.compile(r"^=====\s*صفحة\s*\d+\s*=====\s*$")
INDIC = str.maketrans("0123456789۰۱۲۳۴۵۶۷۸۹", "٠١٢٣٤٥٦٧٨٩٠١٢٣٤٥٦٧٨٩")

def parse_numbered(path, source):
    section, question = "", None
    for line in open(path, encoding="utf-8-sig").read().split("\n"):
        text = line.strip()
        q = re.match(r"^\d+\.\s*السؤال\s*:\s*(.+)$", text)
        if q: question = q.group(1)
        elif text.startswith("الإجابة:") and question:
            items.append((source, section, question, text[8:].strip())); question = None
        elif re.match(r"^الباب \S+\s*:", text) and text.count("الباب") == 1: section = section_title(text)

def parse_contest(path, source):
    section, question, answer, last = "", None, None, ""
    def flush():
        nonlocal question, answer
        if question and answer: items.append((source, section, " ".join(question.split()), "\n".join(answer).strip()))
        question = answer = None
    for line in open(path, encoding="utf-8-sig").read().split("\n"):
        text = line.strip().replace("?", "؟")
        if not text or PAGE.match(text) or text == "[صفحة بلا نص]" or re.fullmatch(r"\(\S{1,3}\)", text): continue
        if re.sub("ـ", "", text) == "الفهرس" and len(items) > 5000: break
        q = re.match(r"^س\s*([٠-٩0-9]+)\s*[:.]\s*(.*)$", text)
        a = re.match(r"^ج\s*([٠-٩0-9]+)\s*[:.]\s*(.*)$", text)
        if q:
            if q.group(1) in ("١", "1") and last and not re.match(r"^[سج]\s*[٠-٩0-9]", last):
                if answer and answer[-1] == last: answer.pop()
                flush(); section = re.sub("ـ", "", last).strip(" ؟")
            flush(); question = q.group(2)
        elif a and question is not None and answer is None: answer = [a.group(2)]
        elif answer is not None: answer.append(text)
        elif question is not None: question += " " + text
        last = text
    flush()

def passages(source, section, title, paragraphs):
    """Cuts the paragraphs under one heading into passages of readable length."""
    part = []
    for paragraph in paragraphs + [None]:
        if paragraph is None or (part and sum(map(len, part)) + len(paragraph) > PASSAGE):
            body = "\n\n".join(part).strip()
            if len(body) > 120: items.append((source, section, title or section, body))
            part = []
        if paragraph: part.append(paragraph)

def parse_kuwait(path, source):
    lines = [l.strip() for l in open(path, encoding="utf-8-sig").read().split("\n")]
    term, title, paragraphs, footnotes, started = "مقدمة", "", [], False, False
    def cut(new_title):
        nonlocal title, paragraphs
        passages(source, term, title, paragraphs); title, paragraphs = new_title, []
    for at, text in enumerate(lines):
        if PAGE.match(text):
            footnotes = False; started = started or "صفحة 5 " in text
            continue
        if re.match(r"^تراجم الفقهاء", text) and at > 9000: break
        if re.fullmatch(r"[ـ_\-]{5,}", text): footnotes = True
        if footnotes or not started or not text or text == "[صفحة بلا نص]" or "|" in text: continue
        text = re.sub(r"\s*\(\s*[٠-٩]{1,2}\s*\)", "", text)
        ahead = [l for l in lines[at + 1:at + 8] if l][:3]
        if len(text) <= 25 and re.fullmatch(r"[\u0621-\u064A\u064B-\u0652 ]+", text) and any(l.startswith("التعريف") for l in ahead):
            cut(""); term = text
        elif len(text) <= 70 and text.endswith(":") and not re.match(r"^[٠-٩\d]", text):
            head = text.strip(" :")
            cut(f"{term} — {head}" if term != "مقدمة" else head)
        elif paragraphs and not re.search(r"[.:؟!»)]$", paragraphs[-1]): paragraphs[-1] += " " + text
        else: paragraphs.append(text)
    cut("")

def better_numbers(pages, other):
    """Takes the numbers of a line from the other reading of the book when the two lines are the same line."""
    plain = lambda line: set(w for w in normalize(re.sub(r"[0-9٠-٩۰-۹]", " ", line)).split(" ") if len(w) > 2)
    theirs = [(plain(l), [g.translate(INDIC) for g in re.findall(r"[0-9٠-٩۰-۹]+", l)]) for l in other.split("\n") if l.strip()]
    group = re.compile(r"[\u200e\u200f]*[0-9٠-٩/“”\"؟]*[0-9٠-٩][0-9٠-٩/“”\"؟]*[\u200e\u200f]*")
    at = 0
    for page in pages:
        for i, line in enumerate(page):
            mine = plain(line)
            if len(mine) < 4: continue
            best, where = 0.0, -1
            for j in range(max(0, at - 5), min(len(theirs), at + 120)):
                words = theirs[j][0]
                score = len(mine & words) / max(1, len(mine | words))
                if score > best: best, where = score, j
            if best < 0.5: continue
            at = where + 1
            found, numbers = group.findall(line), theirs[where][1]
            if found and len(found) == len(numbers) and all(1 <= len(n) <= 4 and not (len(n) > 1 and n[0] == "٠") for n in numbers):
                fresh = iter(numbers)
                page[i] = group.sub(lambda m: next(fresh), line)
    return pages

def parse_history(path, digits_path, source):
    clean = lambda l: re.sub(r"\s+", " ", re.sub(r"[\u200e\u200f_*\"“”|A-Za-z]", " ", l)).replace("»", "،").strip()
    pages = [[l for l in page.split("\n") if l.strip()] for page in open(path, encoding="utf-8").read().split("\f")]
    pages = better_numbers(pages, open(digits_path, encoding="utf-8").read())
    section, title, paragraphs = "", "", []
    for number, page in enumerate(pages):
        if number < 12 or not page: continue
        header = re.sub(r"[^\u0621-\u064A ]", " ", page[0]).strip()
        header = " ".join(header.split())
        if header.startswith("الفهرس") and number > 900: break
        body = page[1:] if len(header) < 45 else page
        if len(header) < 45 and len(header) > 5 and "الموسوعة" not in header and header != section:
            passages(source, section, title, paragraphs); section, title, paragraphs = header, "", []
        for i, raw in enumerate(body):
            text = clean(raw).translate(INDIC)
            if len(re.findall(r"[\u0621-\u064A]", text)) < max(3, len(text) * 0.6): continue
            ended = not paragraphs or re.search(r"[.!؟:]$", paragraphs[-1])
            if ended and len(text) <= 48 and 2 <= len(text.split()) <= 8 and not re.search(r"[.،؛!؟]$", text) and i + 1 < len(body):
                passages(source, section, title, paragraphs); title, paragraphs = text.strip(" :"), []
            elif ended: paragraphs.append(text)
            else: paragraphs[-1] += " " + text
    passages(source, section, title, paragraphs)

# ---- quoted verses: a machine-read verse is replaced by the Quran's own text ----
def skeleton(word): return re.sub("[اوي]", "", normalize(word))
VERSES, WHERE = [], collections.defaultdict(set)
SURAH_NAMES = [MARKS.sub("", s["name"]).replace("سورة ", "").replace("ٱ", "ا") for s in json.load(open("public/data/quran/surahs.json", encoding="utf-8"))["data"]]
for surah in range(1, 115):
    for ayah in json.load(open(f"public/data/quran/quran-uthmani/{surah}.json", encoding="utf-8"))["data"]["ayahs"]:
        text = ayah["text"]
        if ayah["numberInSurah"] == 1 and surah not in (1, 9): text = text.replace("بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ ", "", 1)
        tokens = text.split(" ")
        VERSES.append((surah, ayah["numberInSurah"], tokens, [skeleton(t) for t in tokens]))
        for word in set(VERSES[-1][3]):
            if len(word) > 1: WHERE[word].add(len(VERSES) - 1)

def find_verse(span):
    import math
    words = [w for w in (skeleton(t) for t in span.split()) if len(w) > 1]
    if len(words) < 3: return None
    votes = collections.Counter()
    for word in set(words):
        hits = WHERE.get(word, ())
        for v in hits: votes[v] += math.log(len(VERSES) / len(hits))
    if not votes: return None
    first = last = votes.most_common(1)[0][0]
    covered = lambda a, b: set(w for v in range(a, b + 1) for w in VERSES[v][3])
    missing = lambda a, b: [w for w in words if w not in covered(a, b)]
    for _ in range(6):
        left = missing(first, last)
        if not left: break
        grown = False
        for a, b in ((first, last + 1), (first - 1, last)):
            if 0 <= a and b < len(VERSES) and VERSES[a][0] == VERSES[b][0] and len(left) - len(missing(a, b)) >= min(2, len(left)):
                first, last, grown = a, b, True; break
        if not grown: break
    if 1 - len(missing(first, last)) / len(words) < 0.6: return None
    tokens = [t for v in range(first, last + 1) for t in VERSES[v][2]]
    bones = [b for v in range(first, last + 1) for b in VERSES[v][3]]
    start = next((i for i, b in enumerate(bones) if b in words[:3]), 0)
    end = next((i for i in range(len(bones) - 1, -1, -1) if bones[i] in words[-3:]), len(bones) - 1)
    if not 0.6 * len(words) <= end - start + 1 <= 1.6 * len(words) + 2: start, end = 0, len(tokens) - 1
    ayahs = str(VERSES[first][1]) if first == last else f"{VERSES[first][1]}-{VERSES[last][1]}"
    return " ".join(tokens[start:end + 1]), f"[{SURAH_NAMES[VERSES[first][0] - 1]}: {ayahs}]"

QUOTE = re.compile(r"([«﴿])([^«»﴿﴾\n]{8,900})([»﴾])(\s*[\[(])?")
def repair_verses(text):
    def fix(m):
        span = m.group(2)
        marks, letters = len(MARKS.findall(span)), len(re.findall(r"[\u0621-\u064A]", span))
        if m.group(1) == "«" and marks < 0.3 * max(1, letters): return m.group(0)
        found = find_verse(span)
        if not found: return m.group(1) + MARKS.sub("", span) + m.group(3) + (m.group(4) or "")
        return f"﴿{found[0]}﴾" + (m.group(4) if m.group(4) else f" {found[1]}")
    return QUOTE.sub(fix, text)

def keywords(entries, most=40):
    """The telling words of each prose passage, so a question finds it by more than its heading."""
    import math
    bags = {i: collections.Counter(w for w in normalize(a).split(" ") if len(w) > 2 and not re.search(r"\d", w)) for i, (s, _, _, a) in enumerate(entries) if s in PROSE}
    spread = collections.Counter(w for bag in bags.values() for w in bag)
    out = []
    for i in range(len(entries)):
        bag = bags.get(i)
        if not bag: out.append(""); continue
        ranked = sorted((w for w in bag if spread[w] > 1 and spread[w] < 0.08 * len(bags)), key=lambda w: -bag[w] * math.log(len(bags) / spread[w]))
        out.append(" ".join(ranked[:most]))
    return out

# ---- read everything ----
parse_numbered(f"{SRC}/books/shamila.txt", 2)
if glob.glob(f"{SRC}/quran/*.txt"):

else:
    # Without the first collections' files, their entries are kept as the built bank holds them.
    import difflib
    built = json.load(open(f"{OUT}/index.json", encoding="utf-8"))
    answers = {}
    fresh = [normalize(q) for _, _, q, _ in items]
    for q, (source, section, chunk, at) in zip(built["q"], built["m"]):
        if source > 3: continue
        if source == 2 and difflib.get_close_matches(normalize(q), fresh, 1, 0.8): continue
        if chunk not in answers: answers[chunk] = json.load(open(f"{OUT}/a-{chunk}.json", encoding="utf-8"))
        items.append((source, built["t"][section], q, answers[chunk][at]))
parse_numbered(path, source):
    section, question = "", None
    for line in open(path, encoding="utf-8-sig").read().split("\n"):
        text = line.strip()
        q = re.match(r"^\d+\.\s*السؤال\s*:\s*(.+)$", text)
        if q: question = q.group(1)
        elif text.startswith("الإجابة:") and question:
            items.append((source, section, question, text[8:].strip())); question = None
        elif re.match(r"^الباب \S+\s*:", text) and text.count("الباب") == 1: section = section_title(text)

def parse_contest(path, source):
    section, question, answer, last = "", None, None, ""
    def flush():
        nonlocal question, answer
        if question and answer: items.append((source, section, " ".join(question.split()), "\n".join(answer).strip()))
        question = answer = None
    for line in open(path, encoding="utf-8-sig").read().split("\n"):
        text = line.strip().replace("?", "؟")
        if not text or PAGE.match(text) or text == "[صفحة بلا نص]" or re.fullmatch(r"\(\S{1,3}\)", text): continue
        if re.sub("ـ", "", text) == "الفهرس" and len(items) > 5000: break
        q = re.match(r"^س\s*([٠-٩0-9]+)\s*[:.]\s*(.*)$", text)
        a = re.match(r"^ج\s*([٠-٩0-9]+)\s*[:.]\s*(.*)$", text)
        if q:
            if q.group(1) in ("١", "1") and last and not re.match(r"^[سج]\s*[٠-٩0-9]", last):
                if answer and answer[-1] == last: answer.pop()
                flush(); section = re.sub("ـ", "", last).strip(" ؟")
            flush(); question = q.group(2)
        elif a and question is not None and answer is None: answer = [a.group(2)]
        elif answer is not None: answer.append(text)
        elif question is not None: question += " " + text
        last = text
    flush()

def passages(source, section, title, paragraphs):
    """Cuts the paragraphs under one heading into passages of readable length."""
    part = []
    for paragraph in paragraphs + [None]:
        if paragraph is None or (part and sum(map(len, part)) + len(paragraph) > PASSAGE):
            body = "\n\n".join(part).strip()
            if len(body) > 120: items.append((source, section, title or section, body))
            part = []
        if paragraph: part.append(paragraph)

def parse_kuwait(path, source):
    lines = [l.strip() for l in open(path, encoding="utf-8-sig").read().split("\n")]
    term, title, paragraphs, footnotes, started = "مقدمة", "", [], False, False
    def cut(new_title):
        nonlocal title, paragraphs
        passages(source, term, title, paragraphs); title, paragraphs = new_title, []
    for at, text in enumerate(lines):
        if PAGE.match(text):
            footnotes = False; started = started or "صفحة 5 " in text
            continue
        if re.match(r"^تراجم الفقهاء", text) and at > 9000: break
        if re.fullmatch(r"[ـ_\-]{5,}", text): footnotes = True
        if footnotes or not started or not text or text == "[صفحة بلا نص]" or "|" in text: continue
        text = re.sub(r"\s*\(\s*[٠-٩]{1,2}\s*\)", "", text)
        ahead = [l for l in lines[at + 1:at + 8] if l][:3]
        if len(text) <= 25 and re.fullmatch(r"[\u0621-\u064A\u064B-\u0652 ]+", text) and any(l.startswith("التعريف") for l in ahead):
            cut(""); term = text
        elif len(text) <= 70 and text.endswith(":") and not re.match(r"^[٠-٩\d]", text):
            head = text.strip(" :")
            cut(f"{term} — {head}" if term != "مقدمة" else head)
        elif paragraphs and not re.search(r"[.:؟!»)]$", paragraphs[-1]): paragraphs[-1] += " " + text
        else: paragraphs.append(text)
    cut("")

def better_numbers(pages, other):
    """Takes the numbers of a line from the other reading of the book when the two lines are the same line."""
    plain = lambda line: set(w for w in normalize(re.sub(r"[0-9٠-٩۰-۹]", " ", line)).split(" ") if len(w) > 2)
    theirs = [(plain(l), [g.translate(INDIC) for g in re.findall(r"[0-9٠-٩۰-۹]+", l)]) for l in other.split("\n") if l.strip()]
    group = re.compile(r"[\u200e\u200f]*[0-9٠-٩/“”\"؟]*[0-9٠-٩][0-9٠-٩/“”\"؟]*[\u200e\u200f]*")
    at = 0
    for page in pages:
        for i, line in enumerate(page):
            mine = plain(line)
            if len(mine) < 4: continue
            best, where = 0.0, -1
            for j in range(max(0, at - 5), min(len(theirs), at + 120)):
                words = theirs[j][0]
                score = len(mine & words) / max(1, len(mine | words))
                if score > best: best, where = score, j
            if best < 0.5: continue
            at = where + 1
            found, numbers = group.findall(line), theirs[where][1]
            if found and len(found) == len(numbers) and all(1 <= len(n) <= 4 and not (len(n) > 1 and n[0] == "٠") for n in numbers):
                fresh = iter(numbers)
                page[i] = group.sub(lambda m: next(fresh), line)
    return pages

def parse_history(path, digits_path, source):
    clean = lambda l: re.sub(r"\s+", " ", re.sub(r"[\u200e\u200f_*\"“”|A-Za-z]", " ", l)).replace("»", "،").strip()
    pages = [[l for l in page.split("\n") if l.strip()] for page in open(path, encoding="utf-8").read().split("\f")]
    pages = better_numbers(pages, open(digits_path, encoding="utf-8").read())
    section, title, paragraphs = "", "", []
    for number, page in enumerate(pages):
        if number < 12 or not page: continue
        header = re.sub(r"[^\u0621-\u064A ]", " ", page[0]).strip()
        header = " ".join(header.split())
        if header.startswith("الفهرس") and number > 900: break
        body = page[1:] if len(header) < 45 else page
        if len(header) < 45 and len(header) > 5 and "الموسوعة" not in header and header != section:
            passages(source, section, title, paragraphs); section, title, paragraphs = header, "", []
        for i, raw in enumerate(body):
            text = clean(raw).translate(INDIC)
            if len(re.findall(r"[\u0621-\u064A]", text)) < max(3, len(text) * 0.6): continue
            ended = not paragraphs or re.search(r"[.!؟:]$", paragraphs[-1])
            if ended and len(text) <= 48 and 2 <= len(text.split()) <= 8 and not re.search(r"[.،؛!؟]$", text) and i + 1 < len(body):
                passages(source, section, title, paragraphs); title, paragraphs = text.strip(" :"), []
            elif ended: paragraphs.append(text)
            else: paragraphs[-1] += " " + text
    passages(source, section, title, paragraphs)

# ---- quoted verses: a machine-read verse is replaced by the Quran's own text ----
def skeleton(word): return re.sub("[اوي]", "", normalize(word))
VERSES, WHERE = [], collections.defaultdict(set)
SURAH_NAMES = [MARKS.sub("", s["name"]).replace("سورة ", "").replace("ٱ", "ا") for s in json.load(open("public/data/quran/surahs.json", encoding="utf-8"))["data"]]
for surah in range(1, 115):
    for ayah in json.load(open(f"public/data/quran/quran-uthmani/{surah}.json", encoding="utf-8"))["data"]["ayahs"]:
        text = ayah["text"]
        if ayah["numberInSurah"] == 1 and surah not in (1, 9): text = text.replace("بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ ", "", 1)
        tokens = text.split(" ")
        VERSES.append((surah, ayah["numberInSurah"], tokens, [skeleton(t) for t in tokens]))
        for word in set(VERSES[-1][3]):
            if len(word) > 1: WHERE[word].add(len(VERSES) - 1)

def find_verse(span):
    import math
    words = [w for w in (skeleton(t) for t in span.split()) if len(w) > 1]
    if len(words) < 3: return None
    votes = collections.Counter()
    for word in set(words):
        hits = WHERE.get(word, ())
        for v in hits: votes[v] += math.log(len(VERSES) / len(hits))
    if not votes: return None
    first = last = votes.most_common(1)[0][0]
    covered = lambda a, b: set(w for v in range(a, b + 1) for w in VERSES[v][3])
    missing = lambda a, b: [w for w in words if w not in covered(a, b)]
    for _ in range(6):
        left = missing(first, last)
        if not left: break
        grown = False
        for a, b in ((first, last + 1), (first - 1, last)):
            if 0 <= a and b < len(VERSES) and VERSES[a][0] == VERSES[b][0] and len(left) - len(missing(a, b)) >= min(2, len(left)):
                first, last, grown = a, b, True; break
        if not grown: break
    if 1 - len(missing(first, last)) / len(words) < 0.6: return None
    tokens = [t for v in range(first, last + 1) for t in VERSES[v][2]]
    bones = [b for v in range(first, last + 1) for b in VERSES[v][3]]
    start = next((i for i, b in enumerate(bones) if b in words[:3]), 0)
    end = next((i for i in range(len(bones) - 1, -1, -1) if bones[i] in words[-3:]), len(bones) - 1)
    if not 0.6 * len(words) <= end - start + 1 <= 1.6 * len(words) + 2: start, end = 0, len(tokens) - 1
    ayahs = str(VERSES[first][1]) if first == last else f"{VERSES[first][1]}-{VERSES[last][1]}"
    return " ".join(tokens[start:end + 1]), f"[{SURAH_NAMES[VERSES[first][0] - 1]}: {ayahs}]"

QUOTE = re.compile(r"([«﴿])([^«»﴿﴾\n]{8,900})([»﴾])(\s*[\[(])?")
def repair_verses(text):
    def fix(m):
        span = m.group(2)
        marks, letters = len(MARKS.findall(span)), len(re.findall(r"[\u0621-\u064A]", span))
        if m.group(1) == "«" and marks < 0.3 * max(1, letters): return m.group(0)
        found = find_verse(span)
        if not found: return m.group(1) + MARKS.sub("", span) + m.group(3) + (m.group(4) or "")
        return f"﴿{found[0]}﴾" + (m.group(4) if m.group(4) else f" {found[1]}")
    return QUOTE.sub(fix, text)

def keywords(entries, most=40):
    """The telling words of each prose passage, so a question finds it by more than its heading."""
    import math
    bags = {i: collections.Counter(w for w in normalize(a).split(" ") if len(w) > 2 and not re.search(r"\d", w)) for i, (s, _, _, a) in enumerate(entries) if s in PROSE}
    spread = collections.Counter(w for bag in bags.values() for w in bag)
    out = []
    for i in range(len(entries)):
        bag = bags.get(i)
        if not bag: out.append(""); continue
        ranked = sorted((w for w in bag if spread[w] > 1 and spread[w] < 0.08 * len(bags)), key=lambda w: -bag[w] * math.log(len(bags) / spread[w]))
        out.append(" ".join(ranked[:most]))
    return out

# ---- read everything ----
for path in sorted(glob.glob(f"{SRC}/quran/*.txt"), key=lambda p: (len(p), p)):
    head = open(path, encoding="utf-8").read(600)
    if "معلومات وعلوم القرآن" in head: parse_info(path, 1)
    else: parse_bank(path, 2 if "الفقه والشريعة" in head else 0)
for part, path in enumerate(sorted(glob.glob(f"{SRC}/fiqh/0?.txt")), 1):
    parse_salman(path, 3, ["الأول", "الثاني", "الثالث", "الرابع", "الخامس", "السادس", "السابع"][part - 1])
parse_contest(f"{SRC}/books/ten.txt", 4)
parse_kuwait(f"{SRC}/books/kuwait.txt", 5)
parse_history(f"{SRC}/books/history.txt", f"{SRC}/books/history-digits.txt", 6)
items = [(source, section, repair_verses(q), repair_verses(a)) if source > 3 else (source, section, q, a) for source, section, q, a in items]

# ---- one entry per question ----
seen, unique = set(), []
for source, section, q, a in items:
    key = (source if source != 1 else -1, normalize(q))
    if len(normalize(q)) < 3 or (key in seen and source not in PROSE): continue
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
json.dump({"s": [title for _, title in SOURCES], "f": FIQH, "t": sections, "q": questions, "k": keywords([item for item in unique]), "m": meta},
          open(f"{OUT}/index.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print(len(unique), "questions;", chunks, "answer files;", collections.Counter(item[0] for item in unique))
