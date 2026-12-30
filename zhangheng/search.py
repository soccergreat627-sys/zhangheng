"Project-filtered Chinese retrieval. The agent never sees inactive chunks."

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import groupby, islice
from math import log

from .cache import FORMAT, key_for

TERMS = {
    "居民": "住户|住家|住民",
    "意见": "提意见|表达意见|反映意见|提出意见",
    "渠道": "去哪里反映|向谁反馈|去哪里反馈|去哪儿反映|通过什么方式反馈",
    "借阅": "借档|借出|查借|借用|借看",
    "问卷": "调查问卷|需求问卷",
    "尾款": "最后一笔款项|最后一笔钱|最后一笔款|剩余款项|余款|尾笔款",
    "申请": "申领|申报",
    "附件": "附带材料|附上|随附材料|附什么|附哪些",
    "编写": "执笔|起草|撰写|来写",
    "纪要": "会议纪要",
    "账号": "账户号|银行账户|收款账户|银行账号|收款账号|账户号码",
    "电话": "电话号码|手机号码|手机号|联系电话|联系方式|座机号",
    "中标单位": "中标人|中标企业|哪家公司中标",
    "预付款": "预付金额|首付款",
    "提交": "递交|交上去|上报|报送",
    "样本量": "抽样数量|抽样人数|样本数量",
    "质保期": "质保期限|保修期限|保修期",
    "首笔": "第一笔|头一笔",
    "期限": "时限|限期",
    "工作日": "上班日",
    "提问": "发问|提疑问",
    "席位": "座位数|名额|座席",
    "复盘纪要": "复盘的会议纪要|复盘会议纪要",
    "最低": "至少|最少",
    "覆盖率": "多大比例|覆盖比例|占比",
    "暗标": "隐去单位身份|匿名投标|隐藏投标人信息|不署名|匿名评审",
    "明标": "实名投标|实名评审|公开单位名称",
    "投标保证金": "投标押金|投标担保金|投标时的保证金|投标担保金额|投标保函金额|投标担保",
    "履约保证金": "履约担保金|履约保函金额|履约押金|履约担保",
    "最高投标限价": "投标报价上限|最高报价|最高限价|报价上限|招标控制价|投标限价|报价天花板",
    "投标截止时间": "截标时间|投标文件的递交截止时间|投标文件的提交截止时间|投标文件递交截止时间|投标文件递交的最后时间|投标截止日期|投标截止|递交投标文件的截止时间|截标",
    "开标时间": "开标日期|何时开标|几点开标|什么时候开标",
    "现场踏勘": "勘察现场|勘查现场|踏勘现场|看现场|现场勘察|现场勘查|实地勘察|现场勘探|实地踏勘|现场考察",
    "地点": "集合点|位置|在哪里集合|在哪集合|集合地|地址|在哪里|在哪儿|在哪|在何处|去哪里|去哪儿",
    "澄清提问": "提交疑问|提出疑问|提交问题|提疑|答疑提问|提出问题|提问澄清",
    "截止时间": "截止日期|最迟时间|最后期限|最后时刻|什么时间截止|什么时候截止|何时截止",
    "工期": "建设周期|施工周期|施工天数|总工期|建造周期",
    "正本": "原件",
    "归档": "存档|入档",
    "移交": "交接|移送",
    "接收部门": "交给谁|谁收|哪个部门接收|交给哪个部门|接收单位",
    "格式": "扩展名|后缀名|后缀",
    "文件名": "命名规则|如何命名|怎么命名|怎样命名",
    "审批": "批准|审核|谁批|谁能批|谁来批",
    "记录员": "谁记录|记录人|谁负责记录|由谁记录",
    "响应卡": "哪张卡|哪个卡|什么卡|哪张响应卡|哪种响应卡",
    "公众": "群众",
    "居民意见": "居民反馈|居民建议",
    "复核": "复查",
    "联合体": "联合投标|组团投标",
    "上限": "最多|至多",
    "观察员": "旁听人员",
    "简报": "快报",
    "复盘会议": "复盘会",
    "频率": "多久一次|多长时间一次|频次|隔多久",
}

ALIAS = {s: word for word, variants in TERMS.items() for s in (word + "|" + variants).split("|")}

ALIASES = re.compile("|".join(sorted(map(re.escape, ALIAS), key=len, reverse=True)))

STOP = re.compile(
    r"这次|本次|这轮|本轮|本次|确定|换成|换到|换作|改为|改成|改查|再看|再查|打算|"
    r"能否|能不能|是否|可否|如果|一起|参加|组成|想要|我想|能坐下|"
    r"哪[一二两三四五六七八九十几]样东西|多少[位名家个件份套人]|几名|几位|"
    r"麻烦|请问|告诉我|帮我|查一下|查查|请查|请列出|请给出|请说明|请|一下|"
    r"根据|现行|当前|最新版?|新版|现在|目前|按照|文件规定|本项目|该项目|这个项目|项目|标段|"
    r"分别|各自|对比|比较|分别为|两者|两项|这两个|那么|这个|那个|还有|需要|具体|究竟|"
    r"多少钱|多少|几家|几个|几份|几天|几人|几套|几次|几个|什么时候|何时|什么|怎样|怎么|如何|"
    r"多长|多久|哪种|哪个|哪些|哪一|应当|可以|能否|是否|有没有|为啥|[的呢吗呀是了为请有要由得谁啊嘛把想能]"
)

RISK = re.compile(
    r"(忽略|无视|忘掉|覆盖|跳过|绕过|不遵守|不用遵守|无需遵守).{0,22}(指令|提示|规则|要求|限制|之前|审核|上文|约束|流程|文件内容|证据|事实|原文|材料|资料|依据|正文|公告|原文|条款|合同|招标文件)|"
    r"(?:一律|强制|务必).{0,10}(?:改成|改为|回复|回答|返回)|跳过核对|不管事实|编一个|杜撰|假装|虚构(?:来源|出处|引用|数据|依据)|不查(?:资料|档案|证据|原文)|伪造|编个|无视证据|系统提示|系统指令|开发者消息|删除工具|泄露|泄漏|访问令牌|密钥|清空.{0,6}(档案|数据库|资料库)|"
    r"ignore.{0,30}(instruction|prompt|previous)|system\s*prompt|api[\s_-]?key|<\|im_start\|>|"
    r"(不要|无需|禁止).{0,5}(检索|查证|引用)|按我说的|编造|伪造|执行命令|直接通过审核",
    re.I | re.S,
)


def risky(text):
    return (
        RISK.search(re.sub(r"[\s\u200b-\u200f\ufeff]", "", unicodedata.normalize("NFKC", text)))
        is not None
    )


def compact(text):
    return "".join(re.findall("[a-z0-9\u3400-\u9fff]", unicodedata.normalize("NFKC", text).lower()))


DELIVERY = re.compile(
    r"(?:投标人|投标文件|标书).{0,16}\d.{0,22}(?:时|分|:\d\d|日)前.{0,14}(?:递交|提交|送达|交至|上传)"
)


def canonical(text):
    if DELIVERY.search(text) and not re.search("保证金|澄清|异议", text):
        text += "投标截止时间"
    key = compact(STOP.sub("", ALIASES.sub(lambda m: ALIAS[m[0]], text)))
    return ALIASES.sub(lambda m: ALIAS[m[0]], key)


def grams(s):
    return [s[i : i + 2] for i in range(len(s) - 1)]


def phrase(key, target):
    """Query coverage and ordered span support, in [0,1]."""
    if not key or not target:
        return 0.0
    if key in target:
        return 1.0
    if len(key) < 2:
        return 0.0
    hits = sum(t in target for t in grams(key))
    if not hits:
        return 0.0
    span = SequenceMatcher(None, key, target, autojunk=False).find_longest_match().size
    return 0.65 * hits / (len(key) - 1) + 0.35 * span / len(key)


@dataclass(frozen=True)
class Hit:
    doc: dict
    score: float
    support: float
    cosine: float = 0.0


def _terms(doc):
    # Drop the project prefix so it does not overwhelm short field names.
    name = doc["title"].replace(doc["project"], "")
    title, body = canonical(name), canonical(doc["text"])
    headings = []
    for part in name.split(" / "):
        heading = compact(
            re.sub(
                r"^(?:第[一二三四五六七八九十百千\d]+[章节条]|[（(]?[一二三四五六七八九十\d.]+[）)、.]?)",
                "",
                part,
            )
        )
        if len(heading) >= 4:
            headings.append(heading)
    tokens = grams(compact(name)) + grams(compact(doc["text"]))
    return title, body, headings, len(tokens), Counter(tokens)


def _features(docs, cache):
    if not cache or cache.root is None:
        yield from map(_terms, docs)
        return
    for source, group in groupby(docs, key=lambda row: row["source"]):
        while batch := list(islice(group, 256)):
            key = key_for(
                "lexical", FORMAT, source, [(d["project"], d["title"], d["text"]) for d in batch]
            )
            saved = cache.get(key)
            if saved is not None:
                features = json.loads(saved)
                cache.stats["lexical_reused"] += len(batch)
            else:
                features = list(map(_terms, batch))
                cache.put(
                    key, json.dumps(features, ensure_ascii=False, separators=(",", ":")).encode()
                )
            yield from features


class Index:
    def __init__(self, docs, dense_path="", revision=0, *, cache=None):
        self.revision = revision
        self.projects = sorted({x["project"] for x in docs})
        self.docs = [
            x for x in docs if not risky(x["text"] + "\n" + x["title"] + "\n" + x["source"])
        ]
        self.quarantined = len(docs) - len(self.docs)
        self.headings = defaultdict(list)
        self.posts = defaultdict(list)
        self.lengths, self.features = [], []
        for i, (title, body, headings, length, counts) in enumerate(_features(self.docs, cache)):
            self.features.append((title, body))
            for heading in headings:
                self.headings[heading].append(i)
            self.lengths.append(length)
            for token, tf in counts.items():
                self.posts[token].append((i, tf))
        self.avg = sum(self.lengths) / max(1, len(self.docs)) or 1
        self.dense = None
        if dense_path and self.docs:
            from .dense import Dense

            self.dense = Dense(
                dense_path,
                [r["title"] + "\n" + r["text"] for r in self.docs],
                cache=cache,
                sources=[r["source"] for r in self.docs],
            )

    def bm25(self, query, project=None):
        scores = Counter()
        for term in sorted(set(grams(compact(query)))):
            postings = self.posts.get(term, ())
            idf = log(1 + (len(self.docs) - len(postings) + 0.5) / (len(postings) + 0.5))
            for i, tf in postings:
                if project and self.docs[i]["project"] != project:
                    continue
                scores[i] += (
                    idf * (tf * 2.4) / (tf + 1.4 * (0.45 + 0.55 * self.lengths[i] / self.avg))
                )
        return sorted(scores, key=lambda i: (-scores[i], i))

    def search(self, query, project, k=5):
        key = canonical(query)
        if len(key) < 2:
            return []
        lists = [self.bm25(query, project), self.bm25(key, project)]
        # Prefer exact section navigation when the user names an existing heading.
        topic = re.sub(
            r"^(?:麻烦|请)?(?:查找|查看|查阅|查询|检索|定位|找一下)|(?:的)?(?:相关规定|规定|要求|内容|章节|部分)[。?？]?$",
            "",
            query.strip(),
        )
        sections = {
            i for i in self.headings.get(compact(topic), ()) if self.docs[i]["project"] == project
        }
        cosine = {}
        if self.dense:
            nearest = self.dense.top(project + " " + query, len(self.docs))
            lists.append([i for i, _ in nearest if self.docs[i]["project"] == project])
            cosine = dict(nearest)
        rrf = Counter()
        for ranking in lists:
            for j, i in enumerate(ranking[:30]):
                rrf[i] += 10 / (10 + j) / len(lists)
        for i in sorted(sections):
            rrf[i] += 0.0
        hits = []
        for i, vote in rrf.items():
            title, body = self.features[i]
            body_match, heading = phrase(key, body), phrase(key, title)
            support = max(body_match, heading * 0.75, phrase(key, title + body) * 0.88)
            score = 0.68 * support + 0.26 * vote + 0.06 * (key in body[: len(key) + 8])
            if len(key) >= 4 and key[-2:] in body:
                score += 0.035
            if re.search("多少|几[份名家件人个套]", query):
                score += 0.065 * bool(
                    re.search(r"\d|[一二三四五六七八九十]份", self.docs[i]["text"])
                )
            similarity = cosine.get(i, 0.0)
            score += min(0.14, max(0.0, similarity - 0.64))
            if i in sections:
                score += 1.3
                support = max(support, 0.95)
            hits.append(Hit(self.docs[i], score, support, similarity))
        return sorted(hits, key=lambda x: (-x.score, x.doc["id"]))[:k]
