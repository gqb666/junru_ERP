from backend.write_policy import Decision,classify


def test_write_policy_is_independent_of_user_wording():
    assert classify("cash_summary",granted=True).decision==Decision.ALLOW
    assert classify("delete_file",granted=True).decision==Decision.ASK
    assert classify("delete_file",granted=True,confirmed=True).decision==Decision.ALLOW
    assert classify("delete_file",granted=False).decision==Decision.DENY
