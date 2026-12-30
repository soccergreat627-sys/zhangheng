"""Example-based local intent routing, independent of the question bank and document names.

Kernel ridge on a mixture of character overlap and local sentence embeddings.
The classifier never resolves file identity, writes memory or supplies evidence.
"""

from dataclasses import dataclass
from math import sqrt
from unicodedata import normalize

from engine.documents.articles import ART
from zhangheng.search import risky

EXAMPLES = {
    "overview": (
        "打开这份文件",
        "把这份文件调给我瞧瞧",
        "我想看看这份文件的大致内容",
        "先过一下这份文件",
        "这份文件的整体框架是什么样的",
        "这份文件有几章",
        "这份文件讲的啥",
        "这份文件能概括下吗",
        "先让我瞅一眼目录吧",
        "概览给我一下",
        "大致介绍一下这篇公文",
        "把目录展开给我看看",
        "梳理一下章节脉络",
        "先翻到这份文件看看吧",
        "能不能给我看看这份文件的目录呀",
    ),
    "article": (
        "第九条",
        "第九条写了啥",
        "翻到第九条给我念念",
        "把第九条贴过来",
        "第九条是怎么说的",
        "想读读第九条的原话",
        "第九条原文发我一下",
        "请展示第九条的全文",
        "第九条具体内容",
        "麻烦把第九条找出来",
        "定位到第九条",
        "我想瞧瞧第九条是怎么写的",
        "第九条讲的什么",
    ),
    "edit": (
        "不对我说的是单位",
        "刚才讲错了，应该是第一次",
        "我指的是另外一种情况",
        "换成企业申请呢",
        "改一下，按外地人的算",
        "刚刚说反了，应当是逾期",
        "不是居民，是经营者",
        "前面那条说错了",
        "把条件换一下，其余不动",
        "纠正一下，之前的数字不对",
        "对象弄反了，是承包方",
        "收回刚才那个条件，改成三年",
        "等等，我问的是补交材料，不是延期",
        "口误，是五十人",
    ),
    "multi": (
        "谁来审核，需要多久，找谁复核",
        "申请和变更各收多少",
        "哪天开始，什么时候结束",
        "流程、条件和期限都说一下",
        "个人和单位分别交多少钱",
        "提交材料和办理时限一起查",
        "分别由谁接收，多久答复，能否延期",
        "把两种情形的处罚各列给我",
        "第一次再犯各罚多少",
        "第九条是谁负责，何时办理",
        "把资格、地点和联系人都找出来",
        "能办吗，还得准备什么",
    ),
    "follow": (
        "那它呢",
        "刚才的期限呢",
        "上面说的这个人可以吗",
        "接着刚才那个问",
        "同样条件下呢",
        "要是超过了怎么办",
        "那换个时间呢",
        "接上面，还有什么要求",
        "同一条还有例外吗",
        "那他们需要提交什么",
        "这事儿最晚啥时候",
        "如果没有呢",
        "刚才提到的那个标准呢",
    ),
    "ask": (
        "谁能申请",
        "这份文件的生效时间是什么",
        "这份文件对申请人的要求",
        "这份文件的管理部门是谁",
        "这份文件规定提交几份材料",
        "第九条的截止日期",
        "第九条适用于哪些单位",
        "第九条谁负责办理",
        "第九条中能否延长",
        "第九条不予受理的条件是啥",
        "第九条要交多少钱",
        "到哪儿办手续",
        "可不可以让别人代办",
        "如果申请人失联该怎么办",
        "撤销后重新申请的限制",
        "违约金怎么算",
        "啥时候能拿到结果",
        "什么情况下不予批准",
        "出现违规行为该找哪个部门",
    ),
}


def grams(value):
    return {value[i : i + n] for n in (1, 2, 3) for i in range(len(value) - n + 1)}


def overlap(x, y):
    return len(x & y) / sqrt(max(1, len(x) * len(y)))


def clean(text):
    return "".join(normalize("NFKC", text).casefold().split()).strip("。!?！？，, ")


@dataclass(frozen=True)
class Decision:
    label: str = "uncertain"
    margin: float = 0
    project: str = ""
    article: str = ""


class IntentModel:
    def __init__(self, dense, catalog):
        self.titles = sorted(
            ((clean(item["title"]), item["project"]) for item in catalog),
            key=lambda pair: -len(pair[0]),
        )
        self.classes = list(EXAMPLES)
        pairs = [
            (i, clean(example))
            for i, examples in enumerate(EXAMPLES.values())
            for example in examples
        ]
        self.labels = [i for i, _ in pairs]
        self.bags = [grams(x) for _, x in pairs]
        self.dense = dense
        if dense is not None:
            import numpy as np

            self.vectors = dense.encode_sentences([x for _, x in pairs])
            kernel = np.array([[overlap(a, b) for b in self.bags] for a in self.bags])
            kernel = 0.36 * kernel + 0.64 * (self.vectors @ self.vectors.T)
            self.coef = np.linalg.solve(
                kernel + np.eye(len(pairs)) * 0.15, np.eye(len(self.classes))[self.labels]
            )

    def scores(self, text):
        bag = grams(text)
        lexical = [overlap(bag, item) for item in self.bags]
        if self.dense is None:
            return [
                max(k for j, k in zip(self.labels, lexical) if i == j)
                for i in range(len(self.classes))
            ]
        import numpy as np

        vector = self.dense.encode_sentences([text])[0]
        sim = 0.36 * np.array(lexical) + 0.64 * (self.vectors @ vector)
        return (sim @ self.coef).tolist()

    def predict(self, question):
        text = clean(question)
        if not text or risky(question) or len(text) > 300:
            return Decision()
        # Only mask literal spans. Partial subtitles and conflicting editions are not identities.
        matched = [(k, p) for k, p in self.titles if k and k in text]
        project = ""
        if matched:
            k, p = matched[0]
            stripped = text.replace(k, "", 1)
            if sum(k == x for x, _ in matched) > 1 or any(x in stripped for x, _ in matched):
                return Decision()
            if ("《" in text or "》" in text) and "《" + k + "》" not in text:
                return Decision()
            if "《" + k + "》" in text:
                k = "《" + k + "》"
            text = text.replace(k, "这份文件", 1)
            if not any(
                ch in stripped.replace("《》", "") for ch in "《》0123456789版稿修订废止别不"
            ):
                project = p
        articles = ART.findall(text)
        article = ART.search(text)[0] if len(articles) == 1 else ""
        text = ART.sub("第九条", text)
        scores = self.scores(text)
        first, second = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)[:2]
        margin = scores[first] - scores[second]
        label = self.classes[first]
        if scores[first] < (0.36 if self.dense else 0.44) or margin < 0.16:
            label = "uncertain"
        if label == "article" and not article:
            label = "uncertain"
        return Decision(label, round(margin, 3), project, article)


def understand(s, rt):
    store = rt.context.store
    task = rt.context.task
    task.intent_plan = store.intents.predict(s["question"])
    plan = task.intent_plan
    task.log(
        "本地意图",
        f"{plan.label} · 分差 {plan.margin:.3f} · "
        + ("BGE 与字符核" if store.intents.dense else "字符近邻"),
    )
    return {}


def label(task):
    return getattr(task, "intent_plan", Decision()).label
