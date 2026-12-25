"""Public Java API acceptance for governed execution, reports and access control."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from local import DEFAULT_JAR, agent_service, available_port, java_service
from verify import Client, api, create, materials


def main():
    with TemporaryDirectory(prefix="relay-harness-") as directory:
        root=Path(directory)
        port,agent=available_port(),available_port()
        while agent==port: agent=available_port()
        settings={"RELAY_GRAPH_DB":str(root/"graph.sqlite"),"RELAY_OLLAMA_MODEL":"","RELAY_DIAG_RETRIEVAL":"keyword"}
        group={"RELAY_GROUP_MODE":"true","RELAY_GROUP_USERS":json.dumps({"alice":"harness-alice-test","bob":"harness-bob-test"}),"RELAY_SECURE_COOKIE":"false"}
        with ExitStack() as worker:
            worker.enter_context(agent_service(agent,root,settings))
            with java_service(DEFAULT_JAR,port,agent,root,root,group):
                client=Client(f"http://127.0.0.1:{port}"); client.login("alice","harness-alice-test")
                other=Client(client.url); other.login("bob","harness-bob-test")
                record=create(client,{**materials("Harness"),"configSummary":"","logTail":"CUDA out of memory"})
                path="/experiments/"+record["id"]+"/diagnoses"
                result=api(client,"POST",path,data={})
                run=path+"/"+result["result"]["runId"]
                runtime=api(client,"GET",run+"/runtime")
                assert runtime["executionStatus"]=="WAITING" and runtime["toolCalls"]>0
                assert runtime["usage"]["tokens"] is None
                for suffix in ("/runtime","/report"):
                    api(other,"GET",run+suffix,404)
                api(other,"POST",run+"/terminate",404)
                worker.close(); worker.enter_context(agent_service(agent,root,settings))
                assert api(client,"GET",run+"/runtime")["toolCalls"]==runtime["toolCalls"]
                result=api(client,"POST",run+"/resume",data={"expectedRevision":1,"details":{"configSummary":"batch=8"}})
                assert result["result"]["status"]=="ISSUE_FOUND"
                payload,_=client.exchange("GET","/api"+run+"/report")
                assert b"CUDA out of memory" in payload and result["result"]["runId"].encode() in payload
                assert api(client,"POST",run+"/terminate")["executionStatus"]=="TERMINATED"
                assert api(client,"GET",run+"/runtime")["executionStatus"]=="TERMINATED"
                assert api(client,"GET",run)["result"]["status"]=="ISSUE_FOUND"
                another=api(client,"POST",path,data={})
                stopped=path+"/"+another["result"]["runId"]
                api(client,"POST",stopped+"/terminate")
                api(client,"POST",stopped+"/resume",409,data={"expectedRevision":1,"details":{"configSummary":"batch=4"}})
        print("PASS Harness: restart, cumulative budget, evidence verification, report, runtime, termination and record permissions")


if __name__=="__main__": main()
