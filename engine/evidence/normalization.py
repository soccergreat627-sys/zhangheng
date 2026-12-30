"One compact extractive transaction. A second is only for unresolved choices."

import unicodedata


def norm(t):
    return "".join(unicodedata.normalize("NFKC", t).casefold().split())
