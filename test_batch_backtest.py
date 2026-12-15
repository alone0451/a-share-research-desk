import copy
import threading
import time
from unittest.mock import patch
from batch_backtest import BatchJobs
from fixture_data import FixtureCase
import server
import engine


class BatchTests(FixtureCase):
    def wait(self,jobs,job_id):
        until=time.monotonic()+3
        while time.monotonic()<until:
            s=jobs.status(job_id)
            if s['status'] not in ('计算中','停止中'):return s
            threading.Event().wait(.01)
        self.fail('batch did not finish')

    def test_retry_preserves_original_calendar(self):
        jobs=BatchJobs()
        snapshot=server.batch_snapshot(dict(symbols=['sh600000','sz000001']))
        original=server.bars
        with patch.object(server,'bars',side_effect=lambda s:[] if s=='sz000001' else original(s)[:-1]):
            first=self.wait(jobs,jobs.start(snapshot,60,server.batch_worker)['id'])
        self.assertEqual(first['success'],1)
        done=self.wait(jobs,jobs.retry(first['id'],server.batch_worker)['id'])
        self.assertEqual(done['success'],2)
        self.assertEqual(len({(r['begin'],r['end']) for r in done['rows']}),1)

    def test_actual_worker_counts_skips_failures_and_preserves_configuration(self):
        a=engine.read('account.json');a['stocks']['sz000001']['rule']='';server.store('account.json',a)
        before=(server.DATA/'account.json').read_bytes()
        snapshot=server.batch_snapshot(dict(symbols=list(a['stocks'])))
        rows=[];phases=[];original=server.bars
        def bars(s):return [] if s=='sh600036' else original(s)
        with patch.object(server,'bars',side_effect=bars):
            server.batch_worker(snapshot,60,snapshot['symbols'],threading.Event(),lambda *p:phases.append(p),rows.append)
        self.assertEqual(len(rows),3)
        self.assertEqual(sum(bool(r.get('skipped')) for r in rows),1)
        self.assertEqual(sum(bool(r.get('reason')) and not r.get('skipped') for r in rows),1)
        self.assertEqual(sum(not r.get('reason') for r in rows),1)
        self.assertIn('读取或补取个股历史（含预热）',[p[0] for p in phases])
        self.assertEqual(before,(server.DATA/'account.json').read_bytes())

    def test_job_progress_stop_restore_and_retry_only_unfinished(self):
        jobs=BatchJobs();entered=threading.Event()
        snapshot=dict(symbols=['a','b','c'],account={'capital':100})
        def worker(s,period,pending,cancel,phase,emit):
            phase('补取历史','a');emit(dict(symbol='a',name='A',total=1));entered.set();cancel.wait(2)
        one=jobs.start(snapshot,'10y',worker);self.assertTrue(entered.wait(1))
        snapshot['account']['capital']=999
        self.assertEqual(jobs.status()['done'],1)
        with self.assertRaises(ValueError):jobs.start(snapshot,'5y',worker)
        jobs.stop(one['id']);stopped=self.wait(jobs,one['id'])
        self.assertEqual(stopped['status'],'已停止');self.assertEqual(stopped['done'],1)
        observed=[]
        def retry_worker(s,period,pending,cancel,phase,emit):
            observed.extend([copy.deepcopy(s),period,list(pending)])
            for symbol in pending:emit(dict(symbol=symbol,name=symbol,total=2))
        retried=jobs.retry(one['id'],retry_worker);done=self.wait(jobs,retried['id'])
        self.assertEqual(done['status'],'已完成');self.assertEqual(done['done'],3)
        self.assertEqual(observed[0]['account']['capital'],100)
        self.assertEqual(observed[1],'10y');self.assertEqual(observed[2],['b','c'])
        self.assertEqual(jobs.status(one['id'])['done'],1)
        with self.assertRaises(ValueError):jobs.retry(retried['id'],retry_worker)

    def test_failed_retry_retains_success_and_skipped_rows(self):
        jobs=BatchJobs();calls=[]
        def first(s,p,pending,cancel,phase,emit):
            emit(dict(symbol='a',total=1));emit(dict(symbol='b',reason='未绑定',skipped=True));emit(dict(symbol='c',reason='历史不足'))
        one=jobs.start(dict(symbols=['a','b','c']),'5y',first);self.wait(jobs,one['id'])
        def retry(s,p,pending,cancel,phase,emit):
            calls.extend(pending)
            for symbol in pending:emit(dict(symbol=symbol,total=3))
        two=jobs.retry(one['id'],retry);done=self.wait(jobs,two['id'])
        self.assertEqual(calls,['c']);self.assertEqual(done['success'],2);self.assertEqual(done['skipped'],1);self.assertEqual(done['failed'],0)
        self.assertEqual(len(done['rows']),3)
        with self.assertRaises(ValueError):jobs.status('missing')

    def test_job_snapshot_validation_and_period(self):
        for symbols in [[],['unknown'],['sh600000']*1001]:
            with self.assertRaises(ValueError):server.batch_snapshot(dict(symbols=symbols))
        self.assertEqual(server.batch_snapshot(dict(symbols=['sh600000']*2))['symbols'],['sh600000'])

    def test_batch_download_does_not_block_single_and_reset_is_guarded(self):
        entered=threading.Event()
        release=threading.Event()
        original=server.period_history
        def slow(*args,**kwargs):
            if kwargs.get('cancel') is not None:
                entered.set()
                release.wait(4)
            return original(*args,**kwargs)
        with patch.object(server,'period_history',side_effect=slow),patch.object(server,'batch_jobs',BatchJobs()):
            job=server.dispatch('/api/batch/start',dict(symbols=['sh600000'],days=60))
            try:
                self.assertTrue(entered.wait(1))
                with self.assertRaisesRegex(ValueError,'停止批量'):
                    server.dispatch('/api/initialize',dict(confirm='初始化',choices=['stocks']))
                self.assertTrue(server.dispatch('/api/compare',dict(symbol='sh600000',days=60))['reports'])
                self.assertEqual(server.batch_jobs.status()['status'],'计算中')
            finally:
                release.set()
                self.wait(server.batch_jobs,job['id'])

    def test_frozen_detail_after_retry_and_account_change(self):
        jobs=BatchJobs()
        original=server.bars
        with patch.object(server,'batch_jobs',jobs):
            with patch.object(server,'bars',side_effect=lambda s:[] if s=='sz000001' else original(s)[:-1]):
                first=server.dispatch('/api/batch/start',dict(symbols=['sh600000','sz000001'],days=60))
                prior=self.wait(jobs,first['id'])
            job=self.wait(jobs,jobs.retry(first['id'],server.batch_worker)['id'])
            with patch.object(server,'bars',side_effect=AssertionError),patch.object(server,'read',side_effect=AssertionError):
                for row in job['rows']:
                    detail=server.dispatch('/api/compare',dict(symbol=row['symbol'],days=60,batchId=job['id']))
                    report=next(r for r in detail['reports'] if r['rule']==row['rule'])
                    for key in ['total','end','begin','drawdown','fees','count','holdout']:
                        self.assertEqual(report[key],row[key])
                    self.assertEqual(report['end'],prior['rows'][0]['end'])

    def test_known_gap_retained_and_unknown_retried(self):
        jobs=BatchJobs()
        original=server.bars
        symbols=['sh600000','sh600036','sz000001']
        def rows(s):
            a=original(s)
            if s==symbols[0]:a.pop(-5)
            if s==symbols[1]:a=a[-40:]
            if s==symbols[2]:a.pop(-3)
            return a
        day=original(symbols[0])[-5]['date']
        def evidence(root,kind,online):
            if kind=='listing':return {'600036':original(symbols[1])[-40]['date']}
            return {'600000':[[day+'T09:30:00',day+'T15:00:00']]}
        with patch.object(server,'bars',side_effect=rows),patch.object(server.history_evidence,'records',evidence):
            job=self.wait(jobs,jobs.start(server.batch_snapshot(dict(symbols=symbols)),60,server.batch_worker)['id'])
        self.assertEqual((job['excluded'],job['retryable']),(2,1))
        with patch.object(server,'bars',side_effect=original) as fetch:
            done=self.wait(jobs,jobs.retry(job['id'],server.batch_worker)['id'])
            fetch.assert_called_once_with(symbols[2])
        self.assertEqual((done['success'],done['failed'],done['excluded'],done['retryable']),(1,2,2,0))
        with self.assertRaises(ValueError):jobs.retry(done['id'],server.batch_worker)
