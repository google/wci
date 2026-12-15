# Copyright 2022 Google LLC.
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

"""Decorators and helpers for authenticating WCI webhook requests."""

from collections.abc import Callable
import functools
import hashlib
import hmac
import os
from typing import Any

import flask

API_KEY = os.environ.get('API_KEY')


def _extract_bsp_token() -> str:
  """Extracts the shared webhook token from headers or query parameters."""
  auth_header = flask.request.headers.get('Authorization', '')
  if auth_header.lower().startswith('bearer '):
    return auth_header[7:].strip()
  header_token = flask.request.headers.get('X-WCI-Token', '')
  if header_token:
    return header_token.strip()
  return flask.request.args.get('token', '').strip()


def _verify_whatsapp_signature() -> bool:
  """Verifies Meta's X-Hub-Signature-256 HMAC-SHA256 webhook signature."""
  app_secret = os.environ.get('WHATSAPP_APP_SECRET')
  signature_header = flask.request.headers.get('X-Hub-Signature-256', '')
  if not app_secret or not signature_header:
    return False
  digest = hmac.new(
      app_secret.encode('utf-8'),
      flask.request.get_data(),
      hashlib.sha256,
  ).hexdigest()
  expected_signature = f'sha256={digest}'
  return hmac.compare_digest(signature_header, expected_signature)


def _verify_bsp_token() -> bool:
  """Verifies the shared webhook token for non-Meta BSP partners."""
  expected_token = os.environ.get('WEBHOOK_AUTH_TOKEN')
  provided_token = _extract_bsp_token()
  if not expected_token or not provided_token:
    return False
  return hmac.compare_digest(provided_token, expected_token)


def auth_required(func: Callable[..., Any]) -> Callable[..., Any]:
  """Requires a matching hub.verify_token for webhook challenge requests.

  Args:
    func: The Flask view function to decorate.

  Returns:
    The decorated view function.
  """

  @functools.wraps(func)
  def decorated(*args: Any, **kwargs: Any) -> Any:
    api_key = os.environ.get('API_KEY') or API_KEY
    token = flask.request.args.get('hub.verify_token')

    # Fail closed if API_KEY is unset or hub.verify_token does not match.
    if not api_key or not token or not hmac.compare_digest(api_key, token):
      return flask.abort(403)

    return func(auth_context=True, *args, **kwargs)

  return decorated


def webhook_auth_required(func: Callable[..., Any]) -> Callable[..., Any]:
  """Enforces partner-appropriate authentication on POST /webhook-wci.

  - PARTNER_TYPE=WHATSAPP: validates Meta's X-Hub-Signature-256 header using
    WHATSAPP_APP_SECRET.
  - Other BSPs (BOTMAKER, TAKE, INFOBIP, HERMES): validates WEBHOOK_AUTH_TOKEN
    via Authorization Bearer, X-WCI-Token header, or token query parameter.

  Args:
    func: The Flask view function to decorate.

  Returns:
    The decorated view function.
  """

  @functools.wraps(func)
  def decorated(*args: Any, **kwargs: Any) -> Any:
    partner_type = (os.environ.get('PARTNER_TYPE') or '').strip().upper()
    if partner_type == 'WHATSAPP':
      is_valid = _verify_whatsapp_signature()
    else:
      is_valid = _verify_bsp_token()

    if not is_valid:
      return flask.abort(401)

    return func(*args, **kwargs)

  return decorated
