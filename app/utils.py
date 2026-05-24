import re
PLATE_ALLOWED = re.compile('[^A-ZА-Я0-9]')
LAT_TO_CYR = str.maketrans({'A': 'А', 'B': 'В', 'C': 'С', 'E': 'Е', 'H': 'Н', 'K': 'К', 'M': 'М', 'O': 'О', 'P': 'Р', 'T': 'Т', 'X': 'Х', 'Y': 'У'})
CYR_TO_LAT = str.maketrans({'А': 'A', 'В': 'B', 'С': 'C', 'Е': 'E', 'Н': 'H', 'К': 'K', 'М': 'M', 'О': 'O', 'Р': 'P', 'Т': 'T', 'Х': 'X', 'У': 'Y'})

def normalize_plate(value: str) -> str:
    normalized = value.strip().upper().translate(LAT_TO_CYR)
    normalized = PLATE_ALLOWED.sub('', normalized)
    return normalized

def plate_variants(value: str) -> list[str]:
    base = normalize_plate(value)
    latin = base.translate(CYR_TO_LAT)
    variants = [base]
    if latin != base:
        variants.append(latin)
    return variants
