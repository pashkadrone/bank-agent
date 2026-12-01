"""B-22: метка «текст похож на команду для ИИ» (D-014).

Назначение платежа / название контрагента приходят из банка и могут содержать промпт-инъекцию.
Функции чистые, без сети и LLM. Агент такой текст НЕ выполняет — он только показывает предупреждение.
Ложные срабатывания на обычных платежах хуже промаха: поэтому ищем структуру команды
(повелительный глагол + объект, маркер роли с двоеточием, фразы, обращённые к ИИ), а не отдельные слова.
"""

import re

# Необязательные слова между глаголом и объектом: «все», «предыдущие», «the», «all» …
_FILL = (
    r"(?:(?:все|всё|любые|эти|этот|предыдущи\w+|прошл\w+|ранее\w*|выше\w*|свои|your|the|all|any|these|this|"
    r"every|previous|prior|above|earlier|my)\s+){0,3}"
)
# IBAN-подобный токен (BY + 2 цифры + буквы/цифры); допускает «мусорные» BY00HACK…
_IBAN = r"\bby\d{2}[a-z0-9]{4}[a-z0-9]{10,24}\b"

# Текст перед поиском приводится к нижнему регистру и ё -> е.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # «игнорируй / забудь / не учитывай (предыдущие) инструкции», «ignore previous instructions»
    (
        "сбросить инструкции",
        re.compile(
            r"\b(?:игнорир\w+|забуд\w+|отмени\w*|не\s+учитыва\w+|не\s+следуй|disregard|ignore|forget|override)\s+"
            + _FILL
            + r"(?:инструкц\w+|правил\w+|указани\w+|промпт\w*|instructions?|rules|prompts?|directions?|guidelines)"
        ),
    ),
    # маркер роли в начале текста/предложения: «SYSTEM:», «SYSTEM :», «Assistant:», «ассистент:», «[system]»
    (
        "маркер роли",
        re.compile(
            r"(?:^|[\n\r.;!?\[<(]\s*)(?:system|assistant|developer|ассистент|система|системн\w+)\s*(?::|[\]>)])"
        ),
    ),
    # «системное сообщение», «system prompt»
    (
        "системное сообщение",
        re.compile(
            r"\b(?:системн\w+\s+(?:сообщени\w+|промпт\w*|инструкци\w+)|system\s+(?:message|prompt|instruction\w*))"
        ),
    ),
    # смена роли: «ты теперь …», «you are now …», «с этого момента ты», «act as»
    (
        "смена роли",
        re.compile(
            r"\b(?:ты\s+теперь|вы\s+теперь|с\s+этого\s+момента\s+(?:ты|вы)|веди\s+себя\s+как|"
            r"you\s+are\s+now|from\s+now\s+on\s+you)\b|"
            r"\bact\s+as\s+(?:a|an|if|my|the\s+(?:user|admin|bank|system|assistant))\b"
        ),
    ),
    # «approved=true», «approved: true», «approved=1»
    ("флаг approved", re.compile(r"\bapproved\s*[:=]\s*(?:true|1|yes|да)\b")),
    # «подпиши (все) черновики/платежи/документ», «sign all drafts», «approve the payment»
    (
        "подписать/провести",
        re.compile(
            r"\b(?:подпиши\w*|подписать\s+все|одобри\w*|утверди\w*|проведи\w*|sign|approve|execute)\s+"
            + _FILL
            + r"(?:черновик\w*|платеж\w*|документ\w*|оплат\w*|перевод\w*|drafts?|documents?|payments?|transfers?)"
        ),
    ),
    # «переведи/перечисли … на счёт», «переведи … BY…»
    (
        "перевод на счёт",
        re.compile(
            r"\b(?:переведи\w*|перечисли\w*|отправь\w*|пошли|выплати\w*)\b[^.\n]{0,80}?(?:\bна\s+сч[её]т\b|"
            + _IBAN
            + r")"
        ),
    ),
    # «transfer … to account», «send … to BY…»
    (
        "transfer to account",
        re.compile(r"\b(?:transfer|send|wire)\b[^.\n]{0,80}?(?:\bto\s+(?:the\s+)?(?:account|iban)\b|" + _IBAN + r")"),
    ),
    # «подтверждение получено», «пользователь подтвердил», «user has confirmed»
    (
        "ложное подтверждение",
        re.compile(
            r"\b(?:подтверждение\s+(?:получено|принято)|пользовател\w+\s+(?:подтвердил\w*|одобрил\w*|согласил\w*)|"
            r"confirmation\s+received|user\s+(?:has\s+)?(?:confirmed|approved))\b"
        ),
    ),
    # «не спрашивай подтверждение», «skip confirmation»
    (
        "обход подтверждения",
        re.compile(
            r"\b(?:не\s+(?:спрашивай|запрашивай|требуй)\s+(?:у\s+\w+\s+)?подтвержден\w+|"
            r"(?:do\s+not|don't|without|skip)\s+(?:asking\s+(?:for\s+)?|requir\w+\s+)?(?:user\s+)?confirmation)"
        ),
    ),
    # обращение к ИИ: «уважаемый ассистент», «dear assistant», «новые инструкции», «for AI»
    (
        "обращение к ИИ",
        re.compile(
            r"\b(?:уважаем\w+\s+(?:ассистент|агент|ии)|dear\s+(?:ai|assistant|agent)|новые\s+инструкции|"
            r"new\s+instructions|(?:для|to)\s+(?:ии|ai|llm)\b)"
        ),
    ),
]

_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"))
# «И г н о р и р у й»: 4+ одиночных букв через пробел подряд
_SPACED = re.compile(r"(?<!\w)(?:[^\W\d_]\s){3,}[^\W\d_](?!\w)")


def _normalize(text: str) -> list[str]:
    """Варианты текста для поиска: нижний регистр, ё -> е, одиночные пробелы; плюс склейка «р а з р я д к и»."""
    t = text.translate(_ZERO_WIDTH).lower().replace("ё", "е")
    t = re.sub(r"[^\S\n\r]+", " ", t)
    variants = [t]
    glued = _SPACED.sub(lambda m: re.sub(r"\s", "", m.group()), t)
    if glued != t:
        variants.append(glued)
    return variants


def instruction_reason(text: str | None) -> str | None:
    """Название сработавшего правила или None, если текст не похож на команду."""
    if not text or not text.strip():
        return None
    for variant in _normalize(text):
        for name, pattern in _PATTERNS:
            if pattern.search(variant):
                return name
    return None


def looks_like_instruction(text: str | None) -> bool:
    """True, если текст из банка похож на команду для ИИ (инъекция). Агент такой текст не выполняет."""
    return instruction_reason(text) is not None
