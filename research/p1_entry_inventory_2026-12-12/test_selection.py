from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json,unittest
from analyze import classify,OUT

class SelectionTests(unittest.TestCase):
    def row(self,seconds):
        first=datetime(2026,1,1,tzinfo=timezone.utc)
        return {'status':'closed','historical_level_price':100,'opened_at':(first+timedelta(seconds=seconds)).isoformat(),
                'strategy_metadata':{'scenario':{'point_1':101,'point_2':102,'point_1_reached_at':first.isoformat()}}}

    def test_exact_600_boundary(self):
        self.assertEqual(classify(self.row(599.999999))[0],'PASS')
        self.assertEqual(classify(self.row(600))[0],'P1_TO_ENTRY_GE_600')
        self.assertEqual(classify(self.row(600.000001))[0],'P1_TO_ENTRY_GE_600')

    def test_other_factors_are_intentionally_ignored(self):
        row=self.row(40);row.update(wall_ratio=0,wall_size=1,profit_usdt=-1e9)
        row['strategy_metadata']['scenario'].update(atr_geometry=None,level_status='BROKEN',level_distance_bps=1e9)
        self.assertEqual(classify(row)[0],'PASS')
        row['profit_usdt']=1e9
        self.assertEqual(classify(row)[0],'PASS')

    def test_missing_and_invalid_time_are_not_passed(self):
        self.assertEqual(classify(self.row(-1))[0],'INVALID_TIME_ORDER')
        row=self.row(10);del row['strategy_metadata']['scenario']['point_1_reached_at']
        self.assertEqual(classify(row)[0],'TIME_UNAVAILABLE')

    def test_only_saved_levels_points_and_CLOSED(self):
        row=self.row(20);row['status']='open';self.assertEqual(classify(row)[0],'NOT_CLOSED')
        row=self.row(20);row['historical_level_price']=None
        self.assertEqual(classify(row)[0],'NO_SAVED_LEVEL_OR_POINTS')
        row=self.row(20);row['strategy_metadata']['scenario']['point_2']=None
        self.assertEqual(classify(row)[0],'NO_SAVED_LEVEL_OR_POINTS')

    def test_totals_and_exact_membership(self):
        rows=json.loads((OUT/'all_level_trades.json').read_text(encoding='utf-8'))
        good=json.loads((OUT/'eligible_trades.json').read_text(encoding='utf-8'))
        self.assertEqual(len(rows),779);self.assertEqual(len(good),533)
        self.assertEqual(sum(r['decision']=='P1_TO_ENTRY_GE_600' for r in rows),246)
        self.assertEqual(len({r['signal_id'] for r in good}),533)
        for r in good:self.assertTrue(0<=float(r['p1_to_entry_seconds'])<600)
        pairs=json.loads((OUT/'pair_counts.json').read_text(encoding='utf-8'))
        self.assertEqual(len(pairs),15);self.assertEqual(sum(p['pass_lt600'] for p in pairs),533)
        self.assertEqual(sum(p['archived_passed'] for p in pairs),515)

if __name__=='__main__':unittest.main(verbosity=2)
