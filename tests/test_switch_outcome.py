from unittest.mock import patch

from app.gluetun import switch_outcome


def test_only_verified_target_after_reconnect_is_confirmed():
    with patch('app.gluetun.get_active_server_info') as active:
        assert switch_outcome('vpn', 'A', 'name', False) == 'failed'
        active.assert_not_called()
        active.return_value = dict(name='A', verified=False)
        assert switch_outcome('vpn', 'A', 'name', True) == 'unverified'
        active.return_value = dict(name='A', verified=True)
        assert switch_outcome('vpn', 'B', 'name', True) == 'failed'
        assert switch_outcome('vpn', 'a', 'name', True) == 'connected'
        assert switch_outcome('vpn', 'France', 'country', True) == 'unverified'
