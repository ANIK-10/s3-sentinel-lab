import json
from training.logs import load_events
from sentinel_core.events import normalize_event
from sentinel_core.risk import rule_hits, decide

class Art:
    m = {'rule_limits': {}, 'anonymous_ok': True}

def test_parent_child(tmp_path):
    base = dict(eventSource='s3.amazonaws.com', eventTime='2026-12-09T08:04:28Z', userIdentity={'type':'Root'})
    parent = dict(base, eventName='DeleteObjects', requestID='p', eventID='a', requestParameters={'bucketName':'b'})
    child = dict(base, eventName='DeleteObject', eventID='b', additionalEventData={'parentRequestID':'p'}, resources=[{'type':'AWS::S3::Object','ARN':'arn:aws:s3:::b/f/k'}])
    a,b = tmp_path/'a.json',tmp_path/'b.json'
    a.write_text(json.dumps({'Records':[parent]})); b.write_text(json.dumps({'Records':[child,child]}))
    d=load_events([a,b]); assert d.delete_count.sum()==1 and d.iloc[0]['keys']==['f/k']
    assert load_events(a).delete_count.sum()==1
    assert normalize_event(dict(child,errorCode='AccessDenied'))['delete_count']==0

def test_policy():
    for n,pt,risk in [(4,'iamuser','none'),(5,'iamuser','medium'),(10,'iamuser','high'),(1,'root','medium')]:
        assert decide(False,rule_hits({'delete_count':n,'ptype':pt},Art()),0)['risk']==risk
