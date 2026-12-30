"""
本体定义 —— 整个知识图谱的单一真源（Single Source of Truth）

改动原则：
  1. 只增不改。已发布的编码（如 FATHER）一旦有数据落库就不可更改，只能弃用。
  2. 新增关系必须写清方向语义，否则抽取端和查询端会各理解一套。
  3. 各书专属标签用 APPLIES 标注适用范围，避免红楼出现「战役」这种脏标签。
"""

                                                                    
BOOKS = {
    "HLM":    {"cn": "红楼梦",   "chapters": 120},
    "SANGUO": {"cn": "三国演义", "chapters": 120},
    "SHUIHU": {"cn": "水浒传",   "chapters": 120},
    "XIYOU":  {"cn": "西游记",   "chapters": 100},
}

                                                                       
                     
ENTITY_TYPES = {
    "Person":        {"cn": "人物",     "applies": None},
    "Alias":         {"cn": "称谓",     "applies": None},
    "Faction":       {"cn": "势力/家族", "applies": None},
    "Place":         {"cn": "地点",     "applies": None},
    "Office":        {"cn": "官职/身份", "applies": None},
    "Event":         {"cn": "事件",     "applies": None},
    "Artifact":      {"cn": "物品/法宝", "applies": None},
    "Skill":         {"cn": "法术/武艺", "applies": None},
    "Text":          {"cn": "诗文",     "applies": None},
    "Chapter":       {"cn": "章回",     "applies": None},
    "Concept":       {"cn": "概念",     "applies": None},
          
    "Rank":          {"cn": "星号/座次", "applies": ["SHUIHU"]},
    "Deity":         {"cn": "神祗",     "applies": ["XIYOU"]},
    "Demon":         {"cn": "妖魔",     "applies": ["XIYOU"]},
    "Tribulation":   {"cn": "劫难",     "applies": ["XIYOU"]},
    "Battle":        {"cn": "战役",     "applies": ["SANGUO"]},
    "Stratagem":     {"cn": "计谋",     "applies": ["SANGUO"]},
    "Household":     {"cn": "房头",     "applies": ["HLM"]},
    "Verdict":       {"cn": "判词",     "applies": ["HLM"]},
}

                                                                       
                                               
RELATIONS = {
              
    "FATHER":         {"cn": "父亲",   "note": "父 --FATHER--> 子女"},
    "MOTHER":         {"cn": "母亲",   "note": "母 --MOTHER--> 子女"},
    "SPOUSE":         {"cn": "夫妻",   "note": "对称，存一条即可，查询时双向使用"},
    "CONCUBINE":      {"cn": "妾室",   "note": "夫 --CONCUBINE--> 妾"},
    "SIBLING":        {"cn": "兄弟姐妹", "note": "对称，不区分长幼；长幼若需区分另加属性"},
    "GRANDPARENT":    {"cn": "祖孙",   "note": "祖 --GRANDPARENT--> 孙"},
    "UNCLE":          {"cn": "叔侄",   "note": "叔伯 --UNCLE--> 侄"},
    "IN_LAW":         {"cn": "姻亲",   "note": "对称，泛指非血缘的婚姻联结"},
    "CLAN":           {"cn": "同族",   "note": "同宗同族，方向不重要"},

                 
    "MASTER_SERVANT": {"cn": "主仆",   "note": "主 --MASTER_SERVANT--> 仆"},
    "MASTER_DISCIPLE": {"cn": "师徒",  "note": "师 --MASTER_DISCIPLE--> 徒"},
    "SWORN_BROTHER":  {"cn": "结义",   "note": "对称"},
    "SUBORDINATE":    {"cn": "部属",   "note": "主将 --SUBORDINATE--> 部将"},
    "RULER_SUBJECT":  {"cn": "君臣",   "note": "君 --RULER_SUBJECT--> 臣"},
    "ALLY":           {"cn": "盟友",   "note": "对称，可带 chapter 标注时效"},
    "ENEMY":          {"cn": "敌对",   "note": "对称，可带 chapter 标注时效"},

              
    "PARTICIPATE":    {"cn": "参与",   "note": "人 --PARTICIPATE--> 事件"},
    "INITIATE":       {"cn": "发起",   "note": "人 --INITIATE--> 事件"},
    "OCCUR_AT":       {"cn": "发生于", "note": "事件 --OCCUR_AT--> 地点"},
    "CAUSE":          {"cn": "导致",   "note": "事件 --CAUSE--> 事件"},
    "DIE_AT":         {"cn": "阵亡于", "note": "人 --DIE_AT--> 事件/地点"},

                 
    "RESIDE":         {"cn": "居于",   "note": "人 --RESIDE--> 地点"},
    "LOCATED_IN":     {"cn": "位于",   "note": "地点 --LOCATED_IN--> 地点/势力"},
    "BELONG_TO":      {"cn": "归属",   "note": "人/地点 --BELONG_TO--> 势力"},
    "HOLD":           {"cn": "持有",   "note": "人 --HOLD--> 物品"},
    "USE":            {"cn": "使用",   "note": "人 --USE--> 物品/法术"},
    "GIVE":           {"cn": "赠予",   "note": "人 --GIVE--> 人，物品记 attribute"},

                 
    "ALIAS_OF":       {"cn": "别名",   "note": "别名 --ALIAS_OF--> 正名"},
    "APPEAR_IN":      {"cn": "出场于", "note": "实体 --APPEAR_IN--> 章回"},
    "MENTION_IN":     {"cn": "提及于", "note": "实体 --MENTION_IN--> 章回"},
    "VERSE_IN":       {"cn": "题咏于", "note": "人物 --VERSE_IN--> 诗文"},
    "SERVE_AS":       {"cn": "任/封",  "note": "人 --SERVE_AS--> 官职"},
    "NICKNAME":       {"cn": "绰号",   "note": "人 --NICKNAME--> 称谓（水浒星号、红楼别号）"},
}

                                                                     
ALLOWED_ENTITY = set(ENTITY_TYPES)
ALLOWED_REL = set(RELATIONS)

                    
REL_CN = {k: v["cn"] for k, v in RELATIONS.items()}

                            
SYMMETRIC = {"SPOUSE", "SIBLING", "IN_LAW", "CLAN", "SWORN_BROTHER", "ALLY", "ENEMY"}

                                
INVERSE = {
    "FATHER": "CHILD_OF",
    "MOTHER": "CHILD_OF",
    "MASTER_SERVANT": "SERVANT_OF",
    "MASTER_DISCIPLE": "DISCIPLE_OF",
    "SUBORDINATE": "COMMANDED_BY",
    "RULER_SUBJECT": "SUBJECT_OF",
    "ALIAS_OF": "HAS_ALIAS",
}


def validate_rel(rel: str) -> bool:
    return rel in ALLOWED_REL


def validate_entity(t: str, book_code: str | None = None) -> bool:
    if t not in ENTITY_TYPES:
        return False
    applies = ENTITY_TYPES[t]["applies"]
    return applies is None or book_code in applies


if __name__ == "__main__":
    print(f"实体类型 {len(ENTITY_TYPES)} 个，关系类型 {len(RELATIONS)} 条")
    bad = [k for k, v in RELATIONS.items() if not v.get("note")]
    print("缺方向说明的关系:", bad or "无")
    for code in BOOKS:
        n = sum(1 for t, v in ENTITY_TYPES.items()
                if v["applies"] is None or code in v["applies"])
        print(f"  {BOOKS[code]['cn']}: 可用实体类型 {n}")
