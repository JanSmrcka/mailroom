"""MCP server: what an MCP client may see and do."""
import contextlib
import io
import json

from helpers import StoreCase, action, mail
from mailroom import config, mcp


class Server(StoreCase):
    def setUp(self):
        super().setUp()
        self.save([mail(1, subject="Re: Deploy", body="Secret body text"),
                   mail(2, conversation=2, account="Gmail", subject="Sale"),
                   mail(3, conversation=3, sent=True, subject="Budget")],
                  action_items=[action(1, "Deploy the release"), action(2, "Buy shoes")],
                  waiting_for=[{"email": 3, "who": "Bob Brown", "what": "Approve the budget"}])
        self.share([])

    def share(self, accounts, **more):
        config.config_file().write_text(json.dumps({"mcp_accounts": accounts, **more}))

    def talk(self, *messages):
        out = io.StringIO()
        mcp.serve(io.StringIO("".join(json.dumps(m) + "\n" for m in messages)), out)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def tool(self, name, **arguments):
        reply = self.talk({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": arguments}})[0]["result"]
        text = reply["content"][0]["text"]
        return (text if reply["isError"] else json.loads(text)), reply["isError"]

    def test_handshake_and_tool_list(self):
        replies = self.talk({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                             "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
                            {"jsonrpc": "2.0", "method": "notifications/initialized"},
                            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                            {"jsonrpc": "2.0", "id": 3, "method": "nope"})
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])        # a notification gets no answer
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "mailroom")
        self.assertEqual([t["name"] for t in replies[1]["result"]["tools"]], ["open_items", "set_status", "snooze"])
        self.assertEqual(replies[2]["error"]["code"], -32601)

    def test_nothing_is_shared_until_an_account_is_named(self):
        items, _ = self.tool("open_items")
        self.assertEqual((items["shared_accounts"], items["tasks"], items["waiting_for_reply"]), (0, [], []))

    def test_only_named_accounts_and_only_the_minimum_go_out(self):
        self.share(["work"])
        items, _ = self.tool("open_items")
        self.assertEqual([t["text"] for t in items["tasks"]], ["Deploy the release"])
        self.assertEqual(set(items["tasks"][0]), {"id", "kind", "text", "due", "priority", "from", "thread",
                                                  "received", "replied", "snoozed_until"})
        self.assertEqual([w["question"] for w in items["waiting_for_reply"]], ["Approve the budget"])
        everything = json.dumps(items)
        for secret in ("Secret body text", "Buy shoes", "alice@x", "message://", "Work"):
            self.assertNotIn(secret, everything, secret)

    def test_an_account_switched_off_is_not_shared_even_if_named(self):
        self.share(["Work"], accounts_off=["work"])
        self.assertEqual(self.tool("open_items")[0]["tasks"], [])

    def test_actions_only_on_shared_items(self):
        self.share(["Work"])
        deploy = self.items("id", "text = 'Deploy the release'")[0][0]
        shoes = self.items("id", "text = 'Buy shoes'")[0][0]
        self.assertEqual(self.tool("set_status", id=deploy, status="done"), ({"id": deploy, "status": "done"}, False))
        self.assertEqual(self.items("status", f"id = {deploy}"), [("done",)])
        self.tool("set_status", id=deploy, status="undo")
        self.assertEqual(self.items("status", f"id = {deploy}"), [("open",)])
        message, error = self.tool("set_status", id=shoes, status="done")
        self.assertTrue(error)
        self.assertEqual(self.items("status", f"id = {shoes}"), [("open",)])
        self.assertTrue(self.tool("set_status", id=deploy, status="delete")[1])
        self.assertTrue(self.tool("set_status", id="1; DROP", status="done")[1])
        self.assertEqual(self.tool("snooze", id=deploy, until="2026-12-20")[0]["snoozed_until"], "2026-12-20T08:00")
        self.assertEqual(self.items("snoozed_until", f"id = {deploy}"), [("2026-12-20T08:00",)])

    def test_names_never_carry_an_address(self):
        self.assertEqual([mcp.person(x) for x in ("Alice", "alice@x", "Alice <alice@x>", "", None, "<a@x>")],
                         ["Alice", "?", "Alice", "?", "?", "?"])

    def test_bad_requests_and_failures_keep_the_server_alive(self):
        self.share(["Work"])
        self.patch(mcp, "open_items", lambda cfg: (_ for _ in ()).throw(RuntimeError("boom")))
        with contextlib.redirect_stderr(io.StringIO()):   # the traceback goes to the local log only
            replies = self.talk({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": []},
                                {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                 "params": {"name": "open_items", "arguments": "x"}},
                                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "open_items"}},
                                {"jsonrpc": "2.0", "id": 4, "result": {}},
                                {"jsonrpc": "2.0", "id": 5, "method": "initialize",
                                 "params": {"protocolVersion": "1999"}})
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 5])     # the client's own response gets no answer
        self.assertEqual([replies[0]["error"]["code"], replies[1]["error"]["code"]], [-32602, -32602])
        self.assertEqual((replies[2]["result"]["isError"], replies[2]["result"]["content"][0]["text"]),
                         (True, "Mailroom failed on this call."))
        self.assertEqual(replies[3]["result"]["protocolVersion"], mcp.PROTOCOL)

    def test_garbage_on_the_wire_gets_an_error_not_a_crash(self):
        out = io.StringIO()
        mcp.serve(io.StringIO("not json\n[1, 2]\n\n"), out)
        self.assertEqual([json.loads(l)["error"]["code"] for l in out.getvalue().splitlines()], [-32700, -32600])
