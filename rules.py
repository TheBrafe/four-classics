"""The published entity and relationship whitelist."""
import re
import unicodedata

BOOKS = {
    "HLM": ("红楼梦", 120, ("石头记",)),
    "SANGUO": ("三国演义", 120, ("三国",)),
    "SHUIHU": ("水浒传", 120, ("水浒",)),
    "XIYOU": ("西游记", 100, ("西游",)),
}
TYPES = {
    "Person": "人物", "Faction": "势力／家族", "Place": "地点",
    "Event": "事件", "Artifact": "物品／法宝", "Chapter": "章回",
}
                    
RELATIONS = {
    "FATHER": ("父亲", "Person", "Person", False),
    "MOTHER": ("母亲", "Person", "Person", False),
    "SPOUSE": ("夫妻", "Person", "Person", True),
    "SIBLING": ("兄弟姐妹", "Person", "Person", True),
    "CONCUBINE": ("妾室", "Person", "Person", False),
    "MASTER_SERVANT": ("主仆", "Person", "Person", False),
    "MASTER_DISCIPLE": ("师徒", "Person", "Person", False),
    "SWORN_BROTHER": ("结义", "Person", "Person", True),
    "BELONG_TO": ("归属", "Person", "Faction", False),
    "RESIDE": ("居于", "Person", "Place", False),
    "PARTICIPATE": ("参与", "Person", "Event", False),
    "OCCUR_AT": ("发生于", "Event", "Place", False),
    "HOLD": ("持有", "Person", "Artifact", False),
    "GRANDPARENT": ("祖孙", "Person", "Person", False),
    "COUSIN": ("表亲", "Person", "Person", True),
    "KIN": ("亲戚", "Person", "Person", True),
    "SISTER_IN_LAW": ("嫂嫂", "Person", "Person", False),
    "WET_NURSE": ("乳母", "Person", "Person", False),
    "GODMOTHER": ("寄名干娘", "Person", "Person", False),
    "CONFIDANT": ("知己", "Person", "Person", True),
    "CLASSMATE": ("同窗", "Person", "Person", True),
    "GIFT": ("赠物", "Person", "Person", False),
    "SUPPORTS_LEADER": ("辅佐", "Person", "Person", False),
    "RECOMMENDS": ("举荐", "Person", "Person", False),
    "RESCUES": ("营救", "Person", "Person", False),
    "FACES": ("交锋", "Person", "Person", True),
    "JOINT_ACTION": ("联手", "Person", "Person", True),
    "CAPTURES": ("擒获", "Person", "Person", False),
    "DELEGATES": ("委派", "Person", "Person", False),
    "ENTRUSTS_HEIR": ("托孤", "Person", "Person", False),
    "REWARDS_TITLE": ("册封", "Person", "Person", False),
    "SURRENDERS_TO": ("归降", "Person", "Person", False),
    "TEACHES": ("传授", "Person", "Person", False),
    "GUIDES": ("指点", "Person", "Person", False),
    "ADOPTIVE_PARENT": ("义父子", "Person", "Person", False),
    "MENTION_IN": ("见于章回", "*", "Chapter", False),
}
PERSON_RELATIONS = frozenset(code for code, (_, head, tail, _) in RELATIONS.items()
                             if head == tail == "Person")
                                                                    
REVERSIBLE_ACTIONS = {"GIFT", "RESCUES", "CAPTURES", "DELEGATES", "SURRENDERS_TO",
                      "RECOMMENDS", "TEACHES", "GUIDES"}
RELATION_ALIASES = {data[0]: code for code, data in RELATIONS.items()}
RELATION_ALIASES.update({"夫妇": "SPOUSE", "师傅": "MASTER_DISCIPLE", "师父": "MASTER_DISCIPLE"})


def normalize(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))


def edge_key(head, relation, tail):
    if RELATIONS[relation][3]:
        head, tail = sorted((head, tail))
    return head, relation, tail
