from dataclasses import replace
from seedpass.domain import InputError
from seedpass.accession_editions.service import assemble, inventory, quarantine_summary, resolve
from tests.runtime_data import CaseData


class TestEdition(CaseData):
    def test_future_record_is_absent_at_query_time(self):  # TRAP-42
        before = resolve(self.frame,self.query)
        after = resolve(self.frame,replace(self.query,at=self.query.at+60))
        self.assertNotIn('scheduled-replacement',{x.key for x in before.records})
        self.assertIn('scheduled-replacement',{x.key for x in after.records})

    def test_stale_publication_is_rejected(self):  # TRAP-26
        self.desk.publish(self.demo['incident'])
        with self.assertRaisesRegex(InputError,'expected cursor 1, current 2'):
            self.desk.publish(self.demo['incident'])
        self.assertEqual(self.desk.store.status()['cursor'],2)

    def test_version_replay_restores_old_index(self):  # TRAP-54
        normal = self.desk.decide(self.request,self.actor)
        revision = self.desk.publish(self.demo['incident'])
        updated = self.desk.decide(self.request,self.actor)
        self.assertNotEqual(updated['retrieval']['index_digest'],normal['retrieval']['index_digest'])
        self.assertNotEqual(updated['receipt'],normal['receipt'])
        self.desk.rollback({'expected_cursor':revision['cursor'],'effective':self.query.at,'generation':1})
        restored = self.desk.decide(self.request,self.actor)
        self.assertEqual(restored['retrieval']['index_digest'],normal['retrieval']['index_digest'])
        self.assertNotEqual(restored['receipt'],normal['receipt'])

    def test_invalid_base_card_is_quarantined(self):
        summary = quarantine_summary(self.frame)
        self.assertEqual(summary['total'],1)
        self.assertEqual(summary['reasons'],{'record id and label required':1})
        self.assertNotIn('invalid-record',{x.key for x in self.source.records})

    def test_changes_beyond_activation_do_not_remove_data(self):
        chosen = self.demo['expected']['first']
        alteration = {'changes':[{'id':chosen,'at':self.query.at+3,'action':'withdraw'}]}
        amended = assemble(self.frame.data,alteration,self.query.at-2)
        proposed = self.with_state(**amended)
        eligible = {item.key for item in resolve(proposed,self.query).records}
        self.assertIn(chosen,eligible)
        self.assertEqual(len(amended['issues']),1)

    def test_inventory_counts_only_reader_visible_objects(self):
        overview = inventory(self.frame,self.query)
        self.assertEqual(overview['eligible_records'],len(self.source.records))
        self.assertEqual(overview['quarantined'],1)
        self.assertEqual(overview['generation'],1)

    @staticmethod
    def edition(label, begin, until, updated):
        return {'id':'acc-x','label':label,'begin':begin,'until':until,'updated':updated}

    def adopted_label(self, *editions):
        proposed = self.with_state(records=list(editions))
        picked = {item.key:item.label for item in resolve(proposed,self.query).records}
        return picked.get('acc-x')

    def test_trial_edition_supplies_while_freshest(self):
        base = self.edition('Base archive',9600,21600,10000)
        trial = self.edition('Trial edition',11000,13000,11000)
        self.assertEqual(self.adopted_label(base,trial),'Trial edition')

    def test_reconfirmed_base_conditions_enter_manifest(self):
        base = self.edition('Base archive',9600,21600,11800)
        trial = self.edition('Trial edition',11000,13000,11000)
        self.assertEqual(self.adopted_label(base,trial),'Base archive')

    def test_expired_trial_does_not_hide_base(self):
        base = self.edition('Base archive',9600,21600,10000)
        trial = self.edition('Trial edition',10000,11000,10050)
        self.assertEqual(self.adopted_label(base,trial),'Base archive')

    def withdraw_seed_82(self):
        event = {'changes':[{'id':'seed-82','at':11500,'action':'withdraw'}]}
        return assemble(self.frame.data,event,self.query.at)

    def test_full_replacement_keeps_withdrawals(self):
        withdrawn = self.withdraw_seed_82()
        replaced = assemble(withdrawn,{'records':list(withdrawn['records'])},self.query.at)
        self.assertEqual(replaced['withdrawn'].get('seed-82'),11500)
        eligible = {item.key for item in resolve(self.with_state(**replaced),self.query).records}
        self.assertNotIn('seed-82',eligible)

    def test_late_record_cannot_rewrite_withdrawn_archive(self):
        withdrawn = self.withdraw_seed_82()
        late = {'action':'upsert','id':'seed-82','at':11400,
                'record':{'id':'seed-82','label':'Late rewrite','begin':9600,'until':21600}}
        amended = assemble(withdrawn,{'changes':[late]},self.query.at)
        self.assertEqual(amended['issues'],['seed-82: record predates withdrawal'])
        kept = [row['label'] for row in amended['records'] if row['id']=='seed-82']
        self.assertEqual(kept,['Flatland bean passport'])

    def test_reinstatement_after_withdrawal_applies(self):
        withdrawn = self.withdraw_seed_82()
        newer = {'action':'upsert','id':'seed-82','at':11800,
                 'record':{'id':'seed-82','label':'Reinstated','begin':9600,'until':21600}}
        amended = assemble(withdrawn,{'changes':[newer]},self.query.at)
        self.assertEqual(amended['issues'],[])
        eligible = {item.key for item in resolve(self.with_state(**amended),self.query).records}
        self.assertIn('seed-82',eligible)

    def test_mixed_package_applies_only_compliant_changes(self):
        patch = {'changes':[
            {'action':'upsert','id':'seed-82','at':11900,
             'record':{'id':'seed-82','label':'Compliant update','begin':9600,'until':21600}},
            {'action':'upsert','id':'seed-82','at':12001,
             'record':{'id':'seed-82','label':'Beyond boundary','begin':9600,'until':21600}}]}
        amended = assemble(self.frame.data,patch,12000)
        kept = [row['label'] for row in amended['records'] if row['id']=='seed-82']
        self.assertEqual(kept,['Compliant update'])
        self.assertEqual(amended['issues'],['seed-82: event beyond publication boundary'])
