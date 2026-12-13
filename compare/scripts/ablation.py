"""What each HyperSpeed step contributes: switch one off at a time (clustered peak, 40 riders, 5 seeds).

    python scripts/ablation.py

T = Traditional, H = HyperSpeed. "both shortest picking" gives Traditional the optimal picking walk too.
"""
import _path  # noqa: F401
from hs import engine as E, eta_model as M
from hs.runner import run
from hs.scenario import ScenarioConfig
O=dict(pick=E.pick_plan,reach=E.Env._reach,rep=E.Env._reposition,rs=E.Env._restock_policy,batch=E.MAX_BATCH,sw=E.SWITCH_GAIN_S)
def reset():
    E.pick_plan=O['pick'];E.Env._reach=O['reach'];E.Env._reposition=O['rep'];E.Env._restock_policy=O['rs'];E.MAX_BATCH=O['batch'];E.SWITCH_GAIN_S=O['sw'];M.ENABLED=True
def allopt(): E.pick_plan=lambda i,optimise: O['pick'](i,optimise=True)
def nopick(): E.pick_plan=lambda i,optimise: O['pick'](i,optimise=False)
def nobatch(): E.MAX_BATCH=1
def near(): E.SWITCH_GAIN_S=1e9
def homeonly():
    E.Env._reach=lambda s,r,sid,t: 99999.0 if s.hs and r['home']!=sid else O['reach'](s,r,sid,t)
    E.Env._reposition=lambda s,t,r: s._move(t,r,r['home'],'return')
def reactive():
    def f(s,t,sid,items):
        h=s.hs;s.hs=False
        try:O['rs'](s,t,sid,items)
        finally:s.hs=h
    E.Env._restock_policy=f
def noml(): M.ENABLED=False
K=("avgDeliveryMin","onTimeRate","costPerOrder","etaMaeMin","completeOrderRate","avgPickMin","avgWalkM","avgPickQueueMin","avgRiderWaitMin","totalKm","avgBatchSize","crossStoreAssignments")
print('variant pol',K,flush=True)
for n,f in [('full',lambda:0),('both shortest picking',allopt),('HS list-order picking',nopick),('HS no batching',nobatch),('HS nearest store',near),('HS home riders only',homeonly),('HS reactive restock',reactive),('HS no ML eta',noml)]:
    reset();f();T=[];H=[]
    for s in range(1,6):
        p=run(ScenarioConfig(seed=s,distribution='clustered',demand='peak',riders=40))['policies']
        T.append([p['TRADITIONAL']['kpis'][k] for k in K]);H.append([p['HYPERSPEED']['kpis'][k] for k in K])
    a=lambda X:[round(sum(x[i] for x in X)/5,2) for i in range(len(K))]
    print(n,'T',a(T),flush=True);print(n,'H',a(H),flush=True)
