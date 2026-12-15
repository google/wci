# Copyright 2026 Google LLC.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Unit tests for partner-aware authentication on WCI webhook endpoints."""

import hashlib
import hmac
import importlib
import json
import os
import pathlib
import sys
import types
import unittest
from unittest import mock

import flask

_APP_DIR = str(pathlib.Path(__file__).resolve().parents[1] / 'app')
if _APP_DIR not in sys.path:
  sys.path.insert(0, _APP_DIR)

# Stub external GCP/partner dependencies before importing blueprint.
_mock_partner = mock.MagicMock()
_mock_partner_factory_cls = mock.MagicMock()
_mock_partner_factory_cls.return_value.get.return_value = _mock_partner

_partners_pkg = types.ModuleType('partners')
_partners_factory_mod = types.ModuleType('partners.factory')
_partners_factory_mod.PartnerFactory = _mock_partner_factory_cls

_helpers_pkg = types.ModuleType('helpers')
_helpers_webhook_pkg = types.ModuleType('helpers.webhook')
_helpers_webhook_mod = types.ModuleType('helpers.webhook.helpers')
_helpers_webhook_mod.generate_a_protocol = mock.MagicMock(
    return_value='12345678'
)
_helpers_webhook_mod.get_default_messages = mock.MagicMock(
    return_value={
        'message': 'msg',
        'protocol_message': 'proto',
        'welcome_message': 'welcome',
    }
)
_helpers_webhook_mod.get_domain_from_request = mock.MagicMock(
    return_value='example.com'
)
_helpers_webhook_mod.save_protocol = mock.MagicMock()

sys.modules.setdefault('partners', _partners_pkg)
sys.modules.setdefault('partners.factory', _partners_factory_mod)
sys.modules.setdefault('helpers', _helpers_pkg)
sys.modules.setdefault('helpers.webhook', _helpers_webhook_pkg)
sys.modules.setdefault('helpers.webhook.helpers', _helpers_webhook_mod)


def _create_test_app() -> flask.Flask:
  """Creates a Flask test application with the webhook blueprint."""
  blueprint = importlib.import_module('blueprints.webhook.blueprint')
  app = flask.Flask(__name__)
  app.register_blueprint(blueprint.webhook_page)
  return app


def _sign_payload(secret: str, body: bytes) -> str:
  """Returns the Meta X-Hub-Signature-256 header value for a payload."""
  digest = hmac.new(secret.encode('utf-8'), body, hashlib.sha256).hexdigest()
  return f'sha256={digest}'


class WebhookAuthTestCase(unittest.TestCase):
  """Tests authentication enforcement on WCI webhook routes."""

  def setUp(self) -> None:
    super().setUp()
    _mock_partner.reset_mock()
    _mock_partner_factory_cls.reset_mock()
    _helpers_webhook_mod.save_protocol.reset_mock()
    self.app = _create_test_app()
    self.client = self.app.test_client()
    self.forged_payload = json.dumps({
        'entry': [{
            'changes': [{
                'value': {
                    'messages': [{
                        'from': '5511999999999',
                        'text': {'body': 'Protocol: 99999999'},
                    }]
                }
            }]
        }]
    }).encode('utf-8')

  def test_whatsapp_rejects_unauthenticated_poc_when_secret_unset(self) -> None:
    """Rejects unauthenticated POST /webhook-wci when secret is unset."""
    with mock.patch.dict(os.environ, {'PARTNER_TYPE': 'WHATSAPP'}, clear=True):
      response = self.client.post(
          '/webhook-wci',
          data=self.forged_payload,
          content_type='application/json',
      )
    self.assertEqual(response.status_code, 401)
    _mock_partner.process_message.assert_not_called()

  def test_whatsapp_rejects_missing_signature(self) -> None:
    """Rejects WHATSAPP requests missing X-Hub-Signature-256."""
    env = {'PARTNER_TYPE': 'WHATSAPP', 'WHATSAPP_APP_SECRET': 'meta-secret'}
    with mock.patch.dict(os.environ, env, clear=True):
      response = self.client.post(
          '/webhook-wci',
          data=self.forged_payload,
          content_type='application/json',
      )
    self.assertEqual(response.status_code, 401)
    _mock_partner.process_message.assert_not_called()

  def test_whatsapp_rejects_invalid_signature(self) -> None:
    """Rejects WHATSAPP requests with an invalid X-Hub-Signature-256."""
    env = {'PARTNER_TYPE': 'WHATSAPP', 'WHATSAPP_APP_SECRET': 'meta-secret'}
    with mock.patch.dict(os.environ, env, clear=True):
      response = self.client.post(
          '/webhook-wci',
          data=self.forged_payload,
          content_type='application/json',
          headers={'X-Hub-Signature-256': 'sha256=deadbeef'},
      )
    self.assertEqual(response.status_code, 401)
    _mock_partner.process_message.assert_not_called()

  def test_whatsapp_accepts_valid_signature(self) -> None:
    """Accepts WHATSAPP requests with a valid X-Hub-Signature-256."""
    secret = 'meta-secret'
    signature = _sign_payload(secret, self.forged_payload)
    env = {'PARTNER_TYPE': 'WHATSAPP', 'WHATSAPP_APP_SECRET': secret}
    with mock.patch.dict(os.environ, env, clear=True):
      response = self.client.post(
          '/webhook-wci',
          data=self.forged_payload,
          content_type='application/json',
          headers={'X-Hub-Signature-256': signature},
      )
    self.assertEqual(response.status_code, 200)
    _mock_partner.process_message.assert_called_once()

  def test_bsp_rejects_when_token_unset(self) -> None:
    """Rejects BSP requests when WEBHOOK_AUTH_TOKEN is unset."""
    with mock.patch.dict(os.environ, {'PARTNER_TYPE': 'INFOBIP'}, clear=True):
      response = self.client.post(
          '/webhook-wci',
          data=self.forged_payload,
          content_type='application/json',
      )
    self.assertEqual(response.status_code, 401)
    _mock_partner.process_message.assert_not_called()

  def test_bsp_rejects_wrong_bearer_token(self) -> None:
    """Rejects BSP requests with a mismatched Bearer token."""
    env = {'PARTNER_TYPE': 'HERMES', 'WEBHOOK_AUTH_TOKEN': 'bsp-secret'}
    with mock.patch.dict(os.environ, env, clear=True):
      response = self.client.post(
          '/webhook-wci',
          data=self.forged_payload,
          content_type='application/json',
          headers={'Authorization': 'Bearer wrong-token'},
      )
    self.assertEqual(response.status_code, 401)
    _mock_partner.process_message.assert_not_called()

  def test_bsp_accepts_bearer_header_and_query_token(self) -> None:
    """Accepts BSP requests with valid Bearer, header, or query token."""
    token = 'bsp-secret'
    for partner in ('INFOBIP', 'HERMES', 'BOTMAKER', 'TAKE'):
      _mock_partner.reset_mock()
      env = {'PARTNER_TYPE': partner, 'WEBHOOK_AUTH_TOKEN': token}
      with mock.patch.dict(os.environ, env, clear=True):
        resp_bearer = self.client.post(
            '/webhook-wci',
            data=self.forged_payload,
            content_type='application/json',
            headers={'Authorization': f'Bearer {token}'},
        )
        self.assertEqual(resp_bearer.status_code, 200)

        resp_header = self.client.post(
            '/webhook-wci',
            data=self.forged_payload,
            content_type='application/json',
            headers={'X-WCI-Token': token},
        )
        self.assertEqual(resp_header.status_code, 200)

        resp_query = self.client.post(
            f'/webhook-wci?token={token}',
            data=self.forged_payload,
            content_type='application/json',
        )
        self.assertEqual(resp_query.status_code, 200)
        self.assertEqual(_mock_partner.process_message.call_count, 3)

  def test_get_challenge_and_public_routes(self) -> None:
    """Verifies GET challenge auth and unauthenticated public endpoints."""
    env = {'API_KEY': 'verify-key', 'STATS_OPTIN': 'no'}
    with mock.patch.dict(os.environ, env, clear=True):
      bad_challenge = self.client.get(
          '/webhook-wci?hub.verify_token=wrong&hub.challenge=abc'
      )
      self.assertEqual(bad_challenge.status_code, 403)

      good_challenge = self.client.get(
          '/webhook-wci?hub.verify_token=verify-key&hub.challenge=abc'
      )
      self.assertEqual(good_challenge.status_code, 200)
      self.assertEqual(good_challenge.data, b'abc')

      public_lead = self.client.get('/webhook?id=test-gclid')
      self.assertEqual(public_lead.status_code, 200)

      health = self.client.get('/health_checker')
      self.assertEqual(health.status_code, 200)

  def test_get_challenge_fails_closed_when_api_key_unset(self) -> None:
    """Rejects GET /webhook-wci challenge when API_KEY is unset."""
    with mock.patch.dict(os.environ, {}, clear=True):
      response = self.client.get('/webhook-wci?hub.challenge=abc')
    self.assertEqual(response.status_code, 403)


if __name__ == '__main__':
  unittest.main()
