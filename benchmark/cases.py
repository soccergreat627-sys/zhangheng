"""Synthetic, public contract examples. The application must not import this module."""

from dataclasses import dataclass

OLD = "云岫研修院共享实验室预约办法"
NEW = "云岫研修院共享实验室预约办法（修订版）"
GRANT = "云岫研修院学术交流资助细则"
KIT = "云岫研修院仪器借用管理办法"

# LF-normalized UTF-8. The live suite must refuse even a same-name replacement.
FIXTURES = {
    OLD: "9e11321b6251749a224e534f8b022293ae6f8d8765121237d8584a2b4dca5f8a",
    NEW: "b4e22a150dedd8380a47b462ab233bdb0be5e4dd02919b5fd50a0906940c996f",
    GRANT: "9a844f040d4eddd7c1b35053c3174834fe0adabdbe18b41ce9089033bdf1d8a9",
    KIT: "66ce8e11e26e2918d5b360f1aceeb563704d59e801df8fadd5fdf75408bdbf4b",
}


@dataclass(frozen=True)
class Case:
    kind: str
    question: str
    project: str = ""
    # One expected evidence address and value per question point, in question order.
    # Addresses are article prefixes or one-based (table, row, column) tuples.
    facts: tuple = ()


def opening(title, wording=None):
    return Case("open", wording or title, title)


def article(title, wording, address, phrase):
    return Case("article", wording, title, ((address, phrase),))


def prose(title, wording, address, *values):
    return Case("prose", wording, title, tuple((address, v) for v in values))


def cells(title, wording, row, *values):
    return Case("table", wording, title, tuple(((1, row, c), v) for c, v in enumerate(values, 2)))


OFFLINE = {
    "versions": [
        opening(OLD),
        article(OLD, "第四条原文", "第四条", "提前2个工作日"),
        opening(NEW, f"切换到《{NEW}》"),
        article(NEW, "第4条原文", "第四条", "提前1个工作日"),
        article(NEW, "下一条原文", "第五条", "不超过8小时"),
        article(OLD, "回到第1轮，第四条原文", "第四条", "每周最多预约2次"),
        opening(NEW, "回到第3轮"),
        opening(NEW, "这份文件主要讲了什么？"),
    ],
    "narrow": [
        Case("choices", "打开《云岫研修院共享实验室》"),
        opening(OLD, "第一份"),
        article(OLD, "第六条", "第六条", "2个工作日内答复"),
        Case("clarify", "《云岫研修院共享实验室预约办法（远程版）》"),
        Case("clarify", "第4条原文"),
    ],
    "boundary": [
        opening(KIT, f"请打开《{KIT}》.docx"),
        article(KIT, "第六条原文", "第六条", "续期不超过5天"),
        article(KIT, "上一条原文", "第五条", "同时借用不超过6台"),
        opening(GRANT),
        article(GRANT, "第５条原文", "第五条", "交通补助不超过1200元"),
        Case("clear", "清除上下文"),
        Case("clarify", "第5条原文"),
        Case("clarify", "回到第一轮"),
    ],
    "fresh": [
        Case("clarify", "第二条原文"),
        article(GRANT, f"《{GRANT}》第九条原文", "第九条", "初审通过后6个工作日"),
        opening(KIT),
        opening(GRANT, "打开上一份文件"),
        article(GRANT, "第十条原文", "第十条", "延长期不超过5个工作日"),
    ],
}

LIVE = {
    "conditions": [
        opening(OLD),
        prose(
            OLD,
            "个人预约要提前几个工作日、每次最多几小时、每周最多几次？",
            "第四条",
            "2个工作日",
            "3小时",
            "2次",
        ),
        opening(NEW),
        prose(
            NEW,
            "项目组预约要提前多久，每次能用多久，每周最多预约几次？",
            "第五条",
            "3个工作日",
            "8小时",
            "4次",
        ),
        prose(
            NEW,
            "我说错了，改成个人预约。提前几天提交，每次最多几小时，每周最多几次？",
            "第四条",
            "1个工作日",
            "4小时",
            "3次",
        ),
        Case("missing", "取消预约后，保证金会在几个工作日内退回银行卡？", NEW),
    ],
    "tables": [
        opening(NEW),
        cells(
            NEW,
            "附表里，影像室的可用工位数、预约保证金和换场间隔分别是多少？",
            3,
            "12个",
            "200元",
            "45分钟",
        ),
        cells(NEW, "刚才说错了，我要问的是录音室，还是这三项。", 2, "6个", "100元", "20分钟"),
        opening(KIT),
        cells(
            KIT,
            "微单相机每套备用电池、每套存储卡分别有多少，检查时长是多少？",
            3,
            "3块",
            "2张",
            "15分钟",
        ),
        Case("missing", "全景相机遗失后固定赔偿金额是多少元？", KIT),
    ],
    "switch": [
        opening(GRANT),
        prose(
            GRANT,
            "跨城交流会每人每次的资助上限、交通补助上限、住宿补助上限各多少？",
            "第五条",
            "2600元",
            "1200元",
            "900元",
        ),
        opening(KIT),
        prose(
            KIT,
            "研修生个人借用仪器，最长借几天，同时最多借几台，领用前多久登记？",
            "第四条",
            "7天",
            "2台",
            "1个工作日",
        ),
        prose(GRANT, "回到第1轮，线上交流会每人每次资助上限是多少？", "第六条", "300元"),
        Case("missing", "交流资助申请人必须达到多少分的外语成绩？", GRANT),
    ],
}
