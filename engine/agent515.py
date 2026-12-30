"Document-local hybrid search, trained cross-encoder and span-based conditional reading."

import re

HERE_REF = re.compile(
    r"(?:(?:刚才|刚刚)(?:提到的|说的|看的)?[那这]一?(?:份|部|篇|本)|这(?:一)?(?:份|篇|部|本)(?:材料|文件|文档|规定|办法|通知)?|(?:当前|眼下|正在看|现在看)(?:的)?(?:这个|这份|这部)?(?:材料|文件|文档|规定|办法|通知))"
)

MOVE = re.compile(
    r"回到|回去|说回|转回|换(?:成|回|到)|切(?:换|回|到)|跳(?:回|到)|另[一外]|对比|比较|上一份|前一份|最初|最早|开始那"
)
