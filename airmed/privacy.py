"""Privacy guard. Every record passes through `clean_record` before it is written.

1. Fields whose names suggest people or contacts are refused outright (a collector must never select them).
2. Values that contain an email address or a phone number are blanked, and the run counts them,
   so a source that starts publishing contact details is noticed rather than copied.
"""

import re

FORBIDDEN_FIELD_WORDS = (
    "contact", "email", "e_mail", "phone", "telephone", "fax", "investigator", "official",
    "officer", "person", "firstname", "lastname", "first_name", "last_name", "surname", "qppv", "address",
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Phone numbers in the formats people actually write them. Deliberately NOT "any long run of digits": product
# codes such as NDC 0641-6024-10, licence numbers and EMA ids are data, and must survive (see tests).
PHONE_RE = re.compile(
    r"(?<![\w/.-])(?:"                                            # not inside an id: 10.5155/x.8.3.195-202.1576
    r"\+\d{1,3}[\s.-]?\(?\d{1,4}\)?(?:[\s.-]?\d{2,4}){2,4}"       # +353 1 234 5678, +1-866-850-2876
    r"|\(\d{3}\)\s?\d{3}[\s.-]\d{4}"                            # (866) 850-2876
    r"|\d{3}[\s.-]\d{3}[\s.-]\d{4}"                               # 866-850-2876, 866.850.2876
    r"|0[1-9]\d{0,3}\s\d{3,4}\s?\d{3,4}"                           # 01 234 5678, 087 123 4567 (not "10 000 000 000" in doses)
    r")(?![\w/-])")
DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
# Spam deposits in research indexes (1.6.1, audit 9 Nov 2026): pill adverts whose phone number runs straight into the
# text ("+971-556-394139Abortion Pills...") or sits between symbols ("✚971529704578 ⭕"), which PHONE_RE rightly
# refuses to match inside words. For TITLES of research works only, never for product data: a "+" followed by
# 9 or more digits (separators allowed), a bare run of 11-13 digits, or a messenger name.
SPAM_TITLE_RE = re.compile(r"\+\s?\d(?:[\s-]?\d){8,}|(?<!\d)\d{11,13}(?!\d)|whats\s?app|telegram\s*@", re.I)


class ForbiddenField(Exception):
    pass


def check_fields(fields) -> None:
    for name in fields:
        low = name.lower()
        for word in FORBIDDEN_FIELD_WORDS:
            if word in low:
                raise ForbiddenField(f"field {name!r} looks like personal or contact data ({word!r})")


def _scrub(value, stats: dict, field: str = ""):
    if isinstance(value, str):
        # URLs and DOIs are identifiers, not contact details (a DOI suffix can look like 195-202.1576)
        is_url = value.startswith(("http://", "https://")) or DOI_RE.match(value) is not None
        if EMAIL_RE.search(value) or (not is_url and PHONE_RE.search(value)):
            stats["blanked"] = stats.get("blanked", 0) + 1
            by = stats.setdefault("by_field", {})
            by[field] = by.get(field, 0) + 1
            return ""
        return value
    if isinstance(value, list):
        return [_scrub(v, stats, field) for v in value]
    return value


def clean_record(record: dict, stats: dict) -> dict:
    check_fields(record.keys())
    return {k: _scrub(v, stats, k) for k, v in record.items()}


# ---------------------------------------------------------------------------------------------------------------
# Names of sole traders and individual sponsors. Used where a source mixes company names with personal names in
# one column (FDA DECRS registrants, EU orphan-designation sponsors). Cautious on purpose: a short company name
# with no company word is also treated as personal and withheld.
# a personal-looking name: optional title, 2-3 capitalised words, optional middle initial
PERSON_NAME_RE = re.compile(r"^(?:(?:Dr|Mr|Mrs|Ms|Prof|Professor|Dott|Dottore|Doc)\.?\s+)*[A-Z][A-Za-z'\-]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][A-Za-z'\-]+){1,2}$")
COMPANY_WORD_RE = re.compile(
    r"\b(inc|incorporated|corporation|coproration|corp|llc|l\.l\.c|ltd|ltda|limited|teoranta|co|company|gmbh|mbh|"
    r"sa|sau|spa|plc|pvt|private|bv|nv|ag|kg|kgaa|se|srl|sl|slu|sas|sarl|sam|oy|oyj|ab|as|aps|ad|kft|llp|lp|ulc|"
    r"pte|bhd|kk|cie|lab|labs|laborato\w*|pharm\w*|industr\w*|group|international|manufactur\w*|products?|"
    r"production\w*|health\w*|homecare|chemi\w*|scien\w*|technolog\w*|enterprises?|services?|cent(?:er|re)|"
    r"universit\w*|hospital|clinic|bio\w*|medic\w*|cosmeti\w*|sante|beaute|parfums?|usa|america\w*|france|"
    r"korea|denmark|austria|canada|flanders|global|holdings?|trading|solutions|nutrition|foods?|farms?|"
    r"coop\w*|society|equity|feed\w*|mills?|gardens?|remed\w*|supply|suppliers|supplies|dba|analytic\w*|"
    r"research|development|imaging|radio\w*|isotop\w*|gases?|oxygen|oxide|weld\w*|air|transfill|respiratory|"
    r"pulmonary|container|pack\w*|prepack|ranch|steril\w*|therapeutics|systems|partners|associates|institute|"
    r"foundation|natural|organics?|essentials?|brands?|beauty|skin\w*|care|wellness|distribut\w*|import\w*|"
    r"export\w*|store|shop|nursery|dairy|plant|works|soapworks|ventures|resources|sales|specialt\w*|formul\w*|"
    r"pets?|vet\w*|animal|agri\w*|seed|oils?|soaps?|candles?|herb\w*|botanic\w*|homeopath\w*|apothecary|drugs?|"
    r"rx|dental|ophthalm\w*|optic\w*|derm\w*|aesthetic\w*|minerals?|marine|factors|lipids|polar|controle|"
    r"quimica|sinteticas|resinas|protein|periclase|preserv\w*|isochem|omnichem|caulk|potent|unitypoint|"
    r"home|historical|mirabel|monts|fontaine|amboise|segre|beuvry|leganes|leon|pau|ploermel|saumur|evreux|"
    r"huningue|altkirch|dunkerque|heist|vrsac|vallee|provence|mabs?|summit|keystone|oak|star|xtra|plus)\b",
    re.I)

# geographic, legal-form and institution words that do not occur in personal names
EXTRA_COMPANY_WORD_RE = re.compile(
    r"\b(europe|european|belgium|belgique|ireland|deutschland|germany|nederland|netherlands|italia|italy|"
    r"espana|spain|sverige|sweden|nordic|nordics|international|worldwide|rare|diseases?|fondazione|fundacion|"
    r"fundacao|stiftung|stichting|ets|ae|asa|sprl|bvba|bv|dac|eesv|eood|sia|lda|ehf|oü|uab|doo|ooo|zrt|"
    r"consult\w*|institut\w*|association|associazione|fund|umc|univers\w*|immun\w*|innovations?|clinical|"
    r"trials?|accelerator|applications|developpement|development|pasteur|sanofi|viatris|upjohn|zoetis|"
    r"recordati|cephalon|alexion|telix|avadel|ultimovacs|farmacon|aqualis|regulon|theraguix|satt|sayens|"
    r"telethon|smart|anticancer|gauchers|schering|plough|msd|aventis|sp|vet\w*|onco\w*|gen\w*|thera\w*|"
    r"vax\w*|cell\w*|cure\w*|rx)\b", re.I)


def looks_personal(name: str) -> bool:
    """True when a name looks like a person's: optional titles, 2-3 capitalised words, no company word."""
    name = (name or "").strip()
    if not name:
        return False
    if re.match(r"^(?:Dr|Prof|Professor|Mr|Mrs|Ms)\.?\s", name):
        return not COMPANY_WORD_RE.search(name)
    if not PERSON_NAME_RE.match(name) or COMPANY_WORD_RE.search(name) or EXTRA_COMPANY_WORD_RE.search(name):
        return False
    words = re.sub(r"^(?:(?:Dr|Mr|Mrs|Ms|Prof|Professor|Dott|Dottore|Doc)\.?\s+)*", "", name).split()
    # brand-style spellings are companies, not people: an all-caps word of 2-5 letters (OSE, ERC, QRC, NH),
    # or a capital after a lower-case letter inside a word (MeiraGTx, ReGenesys)
    if any(re.fullmatch(r"[A-Z]{2,5}", w) or re.search(r"[a-z][A-Z]", w) for w in words):
        return False
    return True
