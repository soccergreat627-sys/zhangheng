"Verify addressable table cells and exact paragraph spans. No generated fact can be cited."

import re

from engine.tables.rows import positive

ASK = re.compile(
    "多少|多[大久长高]|几[个项年月日人公里天家时种名处次户条万张亩]|什么|谁|哪个|何时|多久|哪些|能否|是否|怎么|如何"
)


def minimum(q):
    # Lower bound from independently interrogative clauses, not the number of retrieval probes.
    clauses = [z for z in re.split("[。；;，,！？?]", positive(q)) if ASK.search(z)]
    return max(1, min(6, len(clauses)))
