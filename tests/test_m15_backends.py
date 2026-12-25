"""M15.5 execution-backend matrix, selection and replay safety tests."""
import unittest

from dsh_mcp import backends


class CapabilityMatrixTests(unittest.TestCase):
    def test_matrix_covers_three_real_backends(self):
        self.assertEqual(set(backends.CAPABILITY_MATRIX), {"headless", "acp", "native"})
        for name, caps in backends.CAPABILITY_MATRIX.items():
            self.assertEqual(set(caps), set(backends.CAPABILITY_FIELDS), name)
            for field in backends.CAPABILITY_FIELDS:
                self.assertIsInstance(caps[field], bool, (name, field))

    def test_only_verified_backend_is_enabled_by_default(self):
        for name, caps in backends.CAPABILITY_MATRIX.items():
            if caps["enabled_by_default"]:
                self.assertTrue(caps["verified"], name)
            if not caps["verified"]:
                self.assertFalse(caps["enabled_by_default"], name)
        self.assertTrue(backends.CAPABILITY_MATRIX["headless"]["verified"])
        self.assertTrue(backends.CAPABILITY_MATRIX["headless"]["enabled_by_default"])
        for name in ("acp", "native"):
            self.assertFalse(backends.CAPABILITY_MATRIX[name]["verified"], name)
            self.assertFalse(backends.CAPABILITY_MATRIX[name]["enabled_by_default"], name)

    def test_headless_has_no_interactive_roundtrips(self):
        headless = backends.CAPABILITY_MATRIX["headless"]
        self.assertTrue(headless["streaming_events"])
        self.assertTrue(headless["session_resume"])
        self.assertFalse(headless["session_load_existing"])
        self.assertFalse(headless["approval_roundtrip"])
        self.assertFalse(headless["question_roundtrip"])

    def test_acp_has_approval_but_no_load_or_question(self):
        acp = backends.CAPABILITY_MATRIX["acp"]
        self.assertTrue(acp["streaming_events"])
        self.assertTrue(acp["session_resume"])
        self.assertTrue(acp["approval_roundtrip"])
        self.assertFalse(acp["session_load_existing"])
        self.assertFalse(acp["question_roundtrip"])


class SelectBackendTests(unittest.TestCase):
    def test_auto_defaults_to_headless(self):
        result = backends.select_backend()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["backend"], "headless")
        self.assertEqual(result["reason"], "ok")

    def test_explicit_headless_succeeds(self):
        result = backends.select_backend("headless")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["backend"], "headless")

    def test_explicit_headless_missing_approval_capability(self):
        result = backends.select_backend("headless", needs_approval=True)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["backend"])
        self.assertEqual(result["reason"], "capability_missing")
        self.assertEqual(result["missing"], ["approval_roundtrip"])

    def test_explicit_acp_unavailable(self):
        result = backends.select_backend("acp")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["backend"])
        self.assertEqual(result["reason"], "backend_unavailable")

    def test_explicit_acp_available_but_unverified_never_downgrades(self):
        result = backends.select_backend("acp", acp_available=True, needs_approval=True)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["backend"])
        self.assertEqual(result["reason"], "backend_unverified")

    def test_explicit_acp_capability_missing(self):
        for needs in (dict(needs_question=True), dict(needs_load_existing=True)):
            result = backends.select_backend("acp", acp_available=True, **needs)
            self.assertFalse(result["ok"], result)
            self.assertIsNone(result["backend"])
            self.assertEqual(result["reason"], "capability_missing")

    def test_explicit_native_unavailable_and_unverified(self):
        self.assertEqual(backends.select_backend("native")["reason"], "backend_unavailable")
        result = backends.select_backend("native", native_available=True, needs_question=True,
                                         needs_load_existing=True)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["backend"])
        self.assertEqual(result["reason"], "backend_unverified")

    def test_explicit_unverified_backend_requires_allow_unverified(self):
        self.assertEqual(backends.select_backend("acp", acp_available=True)["reason"],
                         "backend_unverified")
        result = backends.select_backend("acp", acp_available=True, needs_approval=True,
                                         allow_unverified=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["backend"], "acp")
        self.assertTrue(result["experimental"])
        native = backends.select_backend("native", native_available=True, needs_question=True,
                                         needs_load_existing=True, allow_unverified=True)
        self.assertTrue(native["ok"], native)
        self.assertEqual(native["backend"], "native")
        self.assertTrue(native["experimental"])

    def test_allow_unverified_still_requires_availability_and_capabilities(self):
        self.assertEqual(backends.select_backend("acp", allow_unverified=True)["reason"],
                         "backend_unavailable")
        missing = backends.select_backend("acp", acp_available=True, needs_question=True,
                                          allow_unverified=True)
        self.assertFalse(missing["ok"], missing)
        self.assertEqual(missing["reason"], "capability_missing")

    def test_allow_unverified_never_changes_auto_or_verified_backend(self):
        auto = backends.select_backend("auto", needs_approval=True, acp_available=True,
                                       allow_unverified=True)
        self.assertFalse(auto["ok"], auto)
        self.assertEqual(auto["reason"], "needs_opt_in")
        verified = backends.select_backend("headless", allow_unverified=True)
        self.assertTrue(verified["ok"], verified)
        self.assertEqual(verified["backend"], "headless")
        self.assertFalse(verified["experimental"])

    def test_unknown_backend_rejected(self):
        result = backends.select_backend("desktop")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["backend"])
        self.assertEqual(result["reason"], "unknown_backend")

    def test_auto_needs_approval_with_unverified_acp_requires_opt_in(self):
        result = backends.select_backend("auto", needs_approval=True, acp_available=True)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["backend"])
        self.assertEqual(result["reason"], "needs_opt_in")
        self.assertEqual(result["candidate"], "acp")

    def test_auto_needs_approval_without_acp_is_capability_missing(self):
        result = backends.select_backend("auto", needs_approval=True)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["backend"])
        self.assertEqual(result["reason"], "capability_missing")
        self.assertEqual(result["missing"], ["approval_roundtrip"])

    def test_auto_needs_question_or_load_requires_native_opt_in(self):
        for flag in ("needs_question", "needs_load_existing"):
            result = backends.select_backend("auto", native_available=True, **{flag: True})
            self.assertFalse(result["ok"], result)
            self.assertIsNone(result["backend"])
            self.assertEqual(result["reason"], "needs_opt_in")
            self.assertEqual(result["candidate"], "native")

    def test_auto_uses_verified_capability_override_without_mutating_matrix(self):
        override = {"acp": {"verified": True}}
        result = backends.select_backend("auto", capabilities=override,
                                         needs_approval=True, acp_available=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["backend"], "acp")
        self.assertFalse(backends.CAPABILITY_MATRIX["acp"]["verified"])
        self.assertFalse(backends.CAPABILITY_MATRIX["acp"]["enabled_by_default"])

    def test_auto_prefers_headless_even_when_acp_available(self):
        result = backends.select_backend("auto", acp_available=True, native_available=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["backend"], "headless")


class ReplayClassificationTests(unittest.TestCase):
    def test_replay_constants(self):
        self.assertEqual(backends.MAX_REPLAY_ATTEMPTS, 2)
        for method in ("list_sessions", "get_session", "read_events",
                       "list_pending_interactions"):
            self.assertIn(method, backends.REPLAY_SAFE_METHODS)
        for method in ("send_message", "approve_interaction", "answer_interaction",
                       "start_task", "run", "tools/call"):
            self.assertNotIn(method, backends.REPLAY_SAFE_METHODS)
        for code in ("ECONNREFUSED", "ENOTFOUND", "EAI_AGAIN"):
            self.assertIn(code, backends.NOT_DELIVERED_CODES)
            self.assertTrue(backends.is_not_delivered(code), code)
        for code in (-32002, "-32002"):
            self.assertNotIn(code, backends.NOT_DELIVERED_CODES)
            self.assertIn(code, backends.AMBIGUOUS_OUTCOME_CODES)
            self.assertFalse(backends.is_not_delivered(code), code)
        self.assertFalse(backends.is_not_delivered(None))
        self.assertFalse(backends.is_not_delivered("ETIMEDOUT"))

    def test_pre_dispatch_failure_can_retry_up_to_limit(self):
        for attempt in (0, 1):
            self.assertEqual(backends.classify_replay("send_message", delivered=False,
                                                      error_code="ECONNREFUSED",
                                                      attempt=attempt),
                             "retry_pre_dispatch")
        self.assertEqual(backends.classify_replay("send_message", delivered=False,
                                                  error_code="ECONNREFUSED", attempt=2),
                         "stop_replay_limit")
        self.assertEqual(backends.classify_replay("send_message", delivered=False,
                                                  error_code="EAI_AGAIN", attempt=0),
                         "retry_pre_dispatch")

    def test_delivered_write_never_replays(self):
        for attempt in (0, 1, 2, 5):
            for code in (None, "ECONNREFUSED", "ETIMEDOUT", "timeout"):
                self.assertEqual(backends.classify_replay("send_message", delivered=True,
                                                          error_code=code, attempt=attempt),
                                 "pending_reconcile")
        for method in ("send_message", "approve_interaction", "start_task", "tools/call"):
            self.assertEqual(backends.classify_replay(method, delivered=True),
                             "pending_reconcile")

    def test_unknown_delivery_write_never_replays(self):
        self.assertEqual(backends.classify_replay("send_message", delivered=False),
                         "pending_reconcile")
        self.assertEqual(backends.classify_replay("send_message", delivered=False,
                                                  error_code="ECONNRESET"),
                         "pending_reconcile")
        # -32002 means "may have run, reply lost": ambiguous, never auto-replayed.
        for code in (-32002, "-32002"):
            for delivered in (False, True):
                self.assertEqual(backends.classify_replay("send_message", delivered=delivered,
                                                          error_code=code, attempt=0),
                                 "pending_reconcile", (code, delivered))

    def test_read_safe_methods_retry_at_most_twice(self):
        for method in ("list_sessions", "get_session", "read_events",
                       "list_pending_interactions"):
            self.assertEqual(backends.classify_replay(method, delivered=True, attempt=0),
                             "retry_read_safe")
            self.assertEqual(backends.classify_replay(method, delivered=True, attempt=1),
                             "retry_read_safe")
            self.assertEqual(backends.classify_replay(method, delivered=True, attempt=2),
                             "stop_replay_limit")
            self.assertEqual(backends.classify_replay(method, delivered=False,
                                                      error_code="ECONNREFUSED", attempt=0),
                             "retry_pre_dispatch")


class LoopbackAuthTests(unittest.TestCase):
    def test_loopback_hosts_accepted(self):
        for host in ("127.0.0.1", "127.0.0.1:8765", "localhost", "LOCALHOST:80",
                     "[::1]", "[::1]:9000"):
            self.assertTrue(backends.verify_loopback_origin(host), host)

    def test_loopback_origins_accepted(self):
        cases = [
            ("127.0.0.1:8765", "http://127.0.0.1:8765"),
            ("localhost:8765", "http://localhost:8765"),
            ("[::1]:9000", "http://[::1]:9000"),
            ("127.0.0.1", "http://127.0.0.1"),
            ("127.0.0.1:80", "http://127.0.0.1"),
            ("127.0.0.1:443", "https://127.0.0.1"),
            ("localhost", "https://localhost"),
        ]
        for host, origin in cases:
            self.assertTrue(backends.verify_loopback_origin(host, origin), (host, origin))
        self.assertTrue(backends.verify_loopback_origin("127.0.0.1:8765",
                                                        "http://127.0.0.1:8765"))

    def test_non_loopback_hosts_rejected(self):
        for host in ("", None, "0.0.0.0", "192.168.1.5", "evil.com",
                     "127.0.0.1.evil.com", "localhost.evil.com", "127.0.0.1:bad",
                     "127.0.0.1:99999", "http://127.0.0.1:8765"):
            self.assertFalse(backends.verify_loopback_origin(host), host)

    def test_bad_origins_rejected(self):
        for origin in ("null", "*", "http://evil.com", "http://127.0.0.1.evil.com",
                       "ftp://127.0.0.1", "http://user@127.0.0.1:8765",
                       "http://127.0.0.1:8765/path", "http://127.0.0.1:8765?x=1",
                       "http://127.0.0.1:99999", "http://127.0.0.1:9999",
                       "http://127.0.0.1", "https://127.0.0.1",
                       "https://localhost"):
            self.assertFalse(backends.verify_loopback_origin("127.0.0.1:8765", origin), origin)
        self.assertFalse(backends.verify_loopback_origin("127.0.0.1:8765",
                                                         "http://127.0.0.1:9999"))

    def test_token_compare(self):
        token = "s3cr3t-token-value"
        self.assertTrue(backends.constant_time_token_eq(token, token))
        self.assertTrue(backends.constant_time_token_eq("t" * 64, "t" * 64))
        self.assertFalse(backends.constant_time_token_eq(token, token + "x"))
        self.assertFalse(backends.constant_time_token_eq(token + "x", token))
        self.assertFalse(backends.constant_time_token_eq("other", token))
        self.assertFalse(backends.constant_time_token_eq("", ""))
        self.assertFalse(backends.constant_time_token_eq("", token))
        self.assertFalse(backends.constant_time_token_eq(token, ""))
        self.assertFalse(backends.constant_time_token_eq(None, token))
        self.assertFalse(backends.constant_time_token_eq(token, None))
        self.assertFalse(backends.constant_time_token_eq(b"bytes", b"bytes"))
        self.assertTrue(backends.constant_time_token_eq("t\u00f6ken", "t\u00f6ken"))


if __name__ == "__main__":
    unittest.main()
