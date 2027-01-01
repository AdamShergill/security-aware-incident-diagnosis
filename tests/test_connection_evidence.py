import unittest
from timing_study.connection import join_flow, extend


class ConnectionTests(unittest.TestCase):
    def test_join_and_cutoff(self):
        flow=("caller",34567,"backend",8080)
        samples={("id","client_flow",2010,flow):4500,(None,"syn_arrival",3100,flow):3200}
        self.assertEqual(join_flow("different",samples,0,0),[])
        events=join_flow("id",samples,0,0)
        self.assertEqual(events,[dict(name="matched_syn",event_us=3100,received_us=4500,arrival_received_us=3200,tuple_received_us=4500)])
        samples["another","client_flow",3500,flow]=4000
        self.assertEqual(join_flow("id",samples,0,0),[])

    def test_only_late_matched_arrival_resolves_abstention(self):
        slots=[dict(kind="request_status",value=502,end_us=2000000,collected_us=2000000)]
        events=[dict(name="matched_syn",event_us=3000000,received_us=3200000)]
        def decide(t):
            state={"decisions":{"security_plus_timing":"insufficient_evidence"}}
            return extend(state,slots,events,t)["decisions"]["security_timing_connection"]
        self.assertEqual(decide(3199999),"insufficient_evidence")
        self.assertEqual(decide(3200000),"non_policy_path_failure")
        events.append(dict(name="matched_syn",event_us=10000,received_us=20000))
        self.assertEqual(decide(3200000),"insufficient_evidence")
