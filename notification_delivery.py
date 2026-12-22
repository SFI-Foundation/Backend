"""Provider-neutral messages; runtime delivery is unconditionally disabled.

No SMTP/HTTP client, credentials, external provider or live dispatch entry point
exists in Phase 2E. Test transport receipts describe in-memory test acceptance.
"""
from dataclasses import dataclass
from typing import Protocol
from pathlib import Path
from sqlalchemy import select
from model.sfi_expiration import Notification
from model.sfi_manufacturer import now
from expiration_tracking import event, render_template, recipient_options, report_rows, local_today, reconcile


@dataclass(frozen=True)
class Message:
    recipient: str
    subject: str
    body: str
    idempotency_key: str


@dataclass(frozen=True)
class Receipt:
    accepted: bool
    identifier: str


class Transport(Protocol):
    def send(self, message: Message) -> Receipt: ...


class DeliveryDisabled:
    def send(self, message):
        return Receipt(False, 'live-delivery-disabled')


class IsolatedTestTransport:
    """In-memory sink only. Never opens sockets or sends external messages."""
    def __init__(self): self.messages={}
    def send(self,message):
        self.messages.setdefault(message.idempotency_key,message)
        return Receipt(True,'isolated-test:'+message.idempotency_key)


def dispatch_isolated(session, transport, configuration):
    """Tests only; caller owns the same singleton lock and transaction as scheduling."""
    database=session.get_bind().engine.url.database or ''
    disposable=(session.get_bind().dialect.name=='sqlite' and (not database or Path(database).resolve().is_relative_to('/tmp'))
        or database.startswith('sfi_phase1_qa_'))
    if session.info.get('reminder_policy_locked') is not True or session.info.get('isolated_notification_test') is not True or type(transport) is not IsolatedTestTransport or not disposable:
        raise ValueError('Dispatch is confined to an explicit disposable test database and in-memory transport')
    from model.sfi_expiration import ReminderPolicy
    policy=session.scalar(select(ReminderPolicy).where(ReminderPolicy.id==1).with_for_update())
    configuration=policy.configuration
    reconcile(session)
    active={r['id'] for r in report_rows(session) if r['lifecycle']=='active'}
    count=0
    for n in session.scalars(select(Notification).where(Notification.state=='scheduled').with_for_update()):
        if n.report_id not in active or n.scheduled_date>local_today(configuration):continue
        # A scheduler run must already have reconciled source, access and preference changes.
        options=recipient_options(session,n.manufacturer_id)
        if not any(v['user_id']==n.recipient_id and v['verified'] and v['opted_in'] for v in options):continue
        content=render_template(n,configuration)
        try:
            receipt=transport.send(Message(n.snapshot['recipient']['email'],content['subject'],content['body'],n.identity))
            if not receipt.accepted:raise ValueError('Test sink rejected message')
            n.state='delivered';n.receipt=receipt.identifier;n.delivered_at=now();n.updated_at=now();count+=1
            event(session,'test_delivered',{},dict(state=n.state,receipt=n.receipt),'Isolated in-memory transport only',notification=n)
        except Exception:
            n.state='failed';n.reason='test_transport_failed';event(session,'test_failed',{},dict(state=n.state),'Isolated transport failure',notification=n)
    return count
