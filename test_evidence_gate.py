"""Offline tests. No API calls, no use of the live database."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from copy import deepcopy
from evidence_gate import apply_gate,enrich
from action_checks import reasons
from role_checks import check_roles,match_passage
from direct_proof import require_proof
from recheck_local import run

class GateTests(unittest.TestCase):
    def setUp(self):
        self.p='SHUIHU-001-0001'
        t='宋江令花荣领兵去守山。'
        self.ix=SimpleNamespace(nodes={k:dict(book='SHUIHU',name=n,kind='Person',aliases=[]) for k,n in [('a','宋江'),('b','花荣')]},
               tokens={self.p:[(0,2,'a'),(3,5,'b')]},rows={self.p:t},hits={})
        v=dict(quotes=[[self.p,t]],reason=t,direction='正向',valid=True,verdict='支持')
        self.row=dict(suggestion='建议通过',label='委派',symmetric=False,rounds=[v,deepcopy(v)])
    def check(self,expected):
        old=deepcopy(self.row['rounds'])
        apply_gate(self.ix,self.row,'a','b')
        self.assertEqual(self.row['suggestion'],expected)
        self.assertEqual(self.row['rounds'],old)
    def test_supported(self):self.check('建议通过')
    def test_bad_vote(self):
        self.row['rounds'][1]['valid']=False
        self.check('人工复核')
    def test_direction(self):
        self.row['rounds'][0]['direction']='反向'
        self.check('人工复核')
    def test_bad_quote(self):
        self.row['rounds'][0]['quotes'][0][1]='没有这句话'
        self.check('人工复核')
    def test_preserve(self):
        for s in ['建议驳回','人工复核','已通过','已驳回']:
            r={'suggestion':s}
            apply_gate(None,r,None,None)
            self.assertEqual(r,{'suggestion':s})
    def test_roles(self):
        for label,t in [('义父子','贤妹认义我父亲了'),('妾室','乙纳甲为妾'),('寄名干娘','就和干娘一样'),('兄弟姐妹','马腾兄子马岱'),('委派','甲打发乙来说'),('持有','接过看时'),('指点','打个暗号')]:
            self.assertTrue(check_roles(label,'甲','乙',t,t))
        self.assertIsNone(check_roles('妾室','甲','乙','甲纳乙为妾',''))
        self.assertIsNone(check_roles('义父子','甲','乙','乙拜甲为义父',''))
    def test_negation(self):
        for label,t in [('交锋','未及交锋'),('归降','吾有一计，可复汉室。姜维来降'),('夫妻','把妹子嫁与秦明'),('营救','孔明令武士去其缚'),('委派','甲将引乙'),('擒获','众军一齐捉住')]:
            self.assertTrue(reasons(label,'甲','乙',t,t,t))
    def test_link(self):
        self.assertTrue(require_proof('交锋','甲','乙','甲叫乙来战'))
        self.assertIsNotNone(match_passage('交锋','甲','乙','甲直取乙，两马相交'))
        self.assertIsNone(match_passage('交锋','甲','乙','甲直取丙，两马相交。乙休息'))
    def test_enrich(self):
        packet={'关系':'委派','原文':{},'其他出处':{}}
        self.assertIn('发出者',enrich(self.ix,dict(head='a',tail='b'),packet)['判定标准'])
    def test_no_overwrite(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'original.json'
            p.write_bytes(b'{}')
            with self.assertRaises(FileExistsError):run(None,None,p,p)
            self.assertEqual(p.read_bytes(),b'{}')
if __name__=='__main__':unittest.main()
