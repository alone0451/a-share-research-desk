"""In-memory batch jobs. Progress survives closing the browser dialog."""
import copy
import threading
import time
import uuid


def retryable(row):
    return bool(row.get('reason') and not row.get('skipped') and row.get('retryable',True))


class BatchJobs:
    def __init__(self):
        self.lock=threading.RLock()
        self.jobs={}
        self.latest=None

    def status(self,job_id=None):
        with self.lock:
            job=self.jobs.get(job_id or self.latest)
            if not job:
                if job_id:raise ValueError('批量任务不存在或服务已重启，请重新开始')
                return {}
            result={k:copy.deepcopy(v) for k,v in job.items() if not k.startswith('_')}
            result['retryable']=sum(map(retryable,result['rows']))
            result['excluded']=result['failed']-result['retryable']
            result['elapsed']=round((job.get('_ended') or time.monotonic())-job['_started'],1)
            return result

    def start(self,snapshot,period,worker,parent=None):
        with self.lock:
            if any(j['status'] in ('计算中','停止中') for j in self.jobs.values()):raise ValueError('已有批量回测正在运行，请先停止或等待完成')
            symbols=list(snapshot['symbols'])
            retained=[]
            if parent:
                retained=[copy.deepcopy(r) for r in parent['rows'] if not retryable(r)]
            kept={r['symbol'] for r in retained}
            pending=[s for s in symbols if s not in kept]
            if not pending:raise ValueError('没有需要重试的股票')
            job_id=uuid.uuid4().hex
            job=dict(id=job_id,days=period,step=snapshot.get('step',5),symbols=symbols,total=len(symbols),done=len(retained),rows=retained,
                     status='计算中',phase='准备基准区间',current='',success=sum(not r.get('reason') for r in retained),
                     failed=sum(bool(r.get('reason')) and not r.get('skipped') for r in retained),skipped=sum(bool(r.get('skipped')) for r in retained),
                     _snapshot=copy.deepcopy(snapshot),_cancel=threading.Event(),_started=time.monotonic())
            self.jobs[job_id]=job;self.latest=job_id
            while len(self.jobs)>8:self.jobs.pop(next(iter(self.jobs)))
            def phase(text,current=''):
                with self.lock:
                    if job['status']=='计算中':job.update(phase=text,current=current)
            def emit(row):
                with self.lock:
                    job['rows'].append(copy.deepcopy(row));job['done']+=1
                    key='skipped' if row.get('skipped') else 'failed' if row.get('reason') else 'success'
                    job[key]+=1
            def run():
                try:
                    worker(job['_snapshot'],period,pending,job['_cancel'],phase,emit)
                    with self.lock:job['status']='已停止' if job['_cancel'].is_set() else '已完成'
                except Exception:
                    with self.lock:
                        job['status']='已停止' if job['_cancel'].is_set() else '失败'
                        job['error']='任务准备失败，请检查历史行情后重试；已完成结果保留。'
                finally:
                    with self.lock:job.update(phase='',current='',_ended=time.monotonic())
            threading.Thread(target=run,daemon=True,name='batch-backtest-'+job_id[:8]).start()
            return self.status(job_id)

    def stop(self,job_id):
        with self.lock:
            if job_id not in self.jobs:raise ValueError('批量任务不存在')
            job=self.jobs[job_id]
            if job['status']=='计算中':
                job['_cancel'].set();job['status']='停止中';job['phase']='等待当前请求结束后停止，不再处理下一只'
            return self.status(job_id)

    def retry(self,job_id,worker):
        with self.lock:
            job=self.jobs.get(job_id)
            if not job:raise ValueError('批量任务不存在')
            return self.start(job['_snapshot'],job['days'],worker,parent=job)
