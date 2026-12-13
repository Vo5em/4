import json,unittest
from pathlib import Path
from audit import atr_at,OUT

def read(name):return json.loads((OUT/name).read_text(encoding='utf-8'))

class InventoryTests(unittest.TestCase):
    def test_identity_and_category_partition(self):
        rows=read('classification.json');pairs=read('pair_counts.json')
        self.assertEqual(len(rows),len({r['key'] for r in rows}))
        self.assertEqual(len(rows),len({r['signal_id'] for r in rows}))
        self.assertEqual(sum(r['closed'] for r in pairs),len(rows))
        self.assertEqual(len(pairs),15)
        for r in pairs:self.assertEqual(r['A']+r['B']+r['C'],r['closed'])

    def test_missing_data_never_means_A_and_failure_beats_unknown(self):
        for row in read('classification.json'):
            if row['rejection_reasons']:self.assertEqual(row['category'],'B')
            elif row['missing_checks']:self.assertEqual(row['category'],'C')
            else:self.assertEqual(row['category'],'A')
            if row['eligible_for_current_entry_atr_replay']:
                self.assertEqual(row['category'],'A')
                self.assertTrue(row['frozen_atr_valid'] and row['raw_trade_tape_48h'])

    def test_snapshot_and_source_links_are_real(self):
        sources=read('sources.json')
        for row in read('unique_trades.json'):
            self.assertTrue(row['origins'])
            self.assertLess(row['primary_source'],len(sources))
            self.assertFalse(row['conflicts'])
        self.assertEqual(read('current_readonly_snapshot.json')['identity']['read_only'],'on')
        self.assertTrue(all(read('current_source_provenance.json')['local_semantic_matches'].values()))

    def test_ATR_is_causal_and_uses_closed_bars_only(self):
        starts=[i*300000 for i in range(600)]
        data={t:(100.,101.,99.,100.) for t in starts}
        now=500*300000
        first=atr_at({'BTCUSDT':(starts,data)},'BTCUSDT',now,set())
        self.assertEqual(first['price'],2.)
        self.assertEqual(first['warmup_bars'],499)
        data[now]=(100.,1e12,1.,100.)
        second=atr_at({'BTCUSDT':(starts,data)},'BTCUSDT',now,set())
        self.assertEqual(first,second)
        self.assertLessEqual(first['bar_end'],now)

    def test_ATR_gap_and_conflicting_bar_are_rejected(self):
        starts=[i*300000 for i in range(300)];data={t:(100.,101.,99.,100.) for t in starts}
        gap=starts[:100]+starts[101:]
        self.assertIsNone(atr_at({'BTCUSDT':(gap,data)},'BTCUSDT',300*300000,set()))
        self.assertIsNone(atr_at({'BTCUSDT':(starts,data)},'BTCUSDT',300*300000,{('BTCUSDT',starts[100])}))

    def test_tape_integrity_and_separate_horizon(self):
        self.assertEqual(len(read('tape_inventory.json')),29)
        self.assertTrue(all(r['raw_sha_matches'] and r['npz_sha_matches'] for r in read('tape_inventory.json')))
        rows=read('classification.json')
        self.assertEqual(sum(r['atr_tape_candidate_to_exit'] for r in rows),58)
        self.assertEqual(sum(r['atr_tape_candidate_48h'] for r in rows),36)
        self.assertEqual(sum(r['eligible_for_current_entry_atr_replay'] for r in rows),0)

    def test_numeric_rejections_have_actual_violations(self):
        for row in read('classification.json'):
            e=row['numeric_evidence']
            if 'SAVED_WALL_LEVEL_DISTANCE_EXCEEDS_CURRENT_ATR_LIMIT' in row['rejection_reasons']:
                self.assertGreater(e['saved_wall_level_distance_bps'],e['current_allowed_wall_level_distance_bps'])
            if 'WALL_NOTIONAL_BELOW_CURRENT_MIN' in row['rejection_reasons']:
                self.assertLess(e['wall_notional'],e['current_min_wall_notional'])

if __name__=='__main__':unittest.main(verbosity=2)
