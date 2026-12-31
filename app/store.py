import json
from datetime import datetime, timedelta, timezone
from sqlalchemy import create_engine, inspect, MetaData, Table, Column, Integer, String, Text, Float, select, func, or_

class WatchConflict(Exception):
    def __init__(self, records):
        self.records = records

class Store:
    def __init__(self, url):
        self.engine = create_engine(url, pool_pre_ping=True,
            connect_args={'check_same_thread': False, 'timeout': 30} if url.startswith('sqlite') else {})
        meta = MetaData()
        self.events = Table('events', meta,
            Column('id', Integer, primary_key=True), Column('received_at', String(40), index=True),
            Column('source', String(180), index=True), Column('sentence_type', String(24), index=True),
            Column('status', String(24), index=True), Column('mmsi', String(16), index=True),
            Column('latitude', Float), Column('longitude', Float), Column('payload', Text),
            Column('icao', String(6), index=True))
        self.jobs = Table('jobs', meta, Column('id', String(40), primary_key=True), Column('payload', Text))
        self.watch = Table('watch_vessels', meta,
            Column('id', Integer, primary_key=True), Column('mmsi', String(9), unique=True),
            Column('imo', String(7), unique=True), Column('name', String(120), nullable=False),
            Column('notes', String(500), nullable=False), Column('created_at', String(40), nullable=False),
            Column('updated_at', String(40), nullable=False), Column('last_alert_at', String(40)))
        self.identities = Table('ais_identities', meta, Column('mmsi', String(9), primary_key=True),
            Column('imo', String(7)), Column('shipname', String(120)))
        self.alerts = Table('watch_alerts', meta, Column('id', Integer, primary_key=True),
            Column('watch_id', Integer, nullable=False), Column('event_id', Integer, nullable=False),
            Column('received_at', String(40), nullable=False), Column('source', String(180)),
            Column('mmsi', String(9)), Column('imo', String(7)), Column('name', String(120)),
            Column('matched_by', String(12)))
        self.settings = Table('settings', meta, Column('key', String(64), primary_key=True), Column('value', Text))
        # 受信部: introduced by ID and token on their TCP connection (app.receivers). Only the token's hash is kept.
        self.receiver_table = Table('receivers', meta, Column('id', String(32), primary_key=True),
            Column('name', String(120), nullable=False), Column('kind', String(16), nullable=False),
            Column('token_hash', String(64), nullable=False), Column('created_at', String(40), nullable=False),
            Column('updated_at', String(40), nullable=False))
        # 管理者・利用者 (app.accounts). Only scrypt hashes of the passwords are kept.
        self.account_table = Table('accounts', meta, Column('name', String(32), primary_key=True),
            Column('role', String(8), nullable=False), Column('password_hash', String(200), nullable=False),
            Column('disabled', Integer, nullable=False, default=0), Column('created_at', String(40), nullable=False),
            Column('updated_at', String(40), nullable=False))
        # System screen: one sample of the counters per minute, and what happened (connections, failures).
        self.samples = Table('system_samples', meta, Column('id', Integer, primary_key=True),
            Column('at', String(40), nullable=False, index=True), Column('payload', Text, nullable=False))
        self.system_events = Table('system_events', meta, Column('id', Integer, primary_key=True),
            Column('at', String(40), nullable=False, index=True), Column('kind', String(32), nullable=False),
            Column('subject', String(120), nullable=False), Column('message', String(500), nullable=False))
        meta.create_all(self.engine)
        if 'icao' not in {c['name'] for c in inspect(self.engine).get_columns('events')}:
            # Databases created before ADS-B support: add the column in place, keep all rows.
            with self.engine.begin() as c:
                c.exec_driver_sql('ALTER TABLE events ADD COLUMN icao VARCHAR(6)')
                c.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_events_icao ON events (icao)')
        if url.startswith('sqlite'):
            with self.engine.connect() as c: c.exec_driver_sql('PRAGMA journal_mode=WAL')

    def receivers(self):
        """Registered receivers without their token hashes."""
        with self.engine.connect() as c:
            return [{k: v for k, v in dict(r._mapping).items() if k != 'token_hash'}
                    for r in c.execute(select(self.receiver_table).order_by(self.receiver_table.c.id))]

    def receiver(self, receiver_id):
        """One receiver with its token hash (for checking an introduction), or None."""
        with self.engine.connect() as c:
            row = c.execute(select(self.receiver_table).where(self.receiver_table.c.id == receiver_id)).first()
            return dict(row._mapping) if row else None

    def set_receiver(self, receiver_id, name, kind, token_hash):
        now = datetime.now(timezone.utc).isoformat()
        with self.engine.begin() as c:
            old = c.execute(select(self.receiver_table.c.created_at).where(self.receiver_table.c.id == receiver_id)).first()
            c.execute(self.receiver_table.delete().where(self.receiver_table.c.id == receiver_id))
            c.execute(self.receiver_table.insert().values(id=receiver_id, name=name, kind=kind, token_hash=token_hash,
                                                          created_at=old[0] if old else now, updated_at=now))

    def delete_receiver(self, receiver_id):
        with self.engine.begin() as c:
            return c.execute(self.receiver_table.delete().where(self.receiver_table.c.id == receiver_id)).rowcount > 0

    def accounts(self, with_hashes=False):
        cols = [c for c in self.account_table.c if with_hashes or c.name != 'password_hash']
        with self.engine.connect() as c:
            return [dict(r._mapping, disabled=bool(r.disabled))
                    for r in c.execute(select(*cols).order_by(self.account_table.c.name))]

    def account(self, name):
        with self.engine.connect() as c:
            row = c.execute(select(self.account_table).where(self.account_table.c.name == name)).first()
        return dict(row._mapping, disabled=bool(row.disabled)) if row else None

    def account_public(self, name):
        account = self.account(name)
        if account: account.pop('password_hash')
        return account

    def set_account(self, name, role=None, password_hash=None, disabled=None):
        """Create (role and password_hash required) or change the given fields of an account."""
        now = datetime.now(timezone.utc).isoformat()
        with self.engine.begin() as c:
            old = c.execute(select(self.account_table).where(self.account_table.c.name == name)).first()
            if old is None:
                if not role or not password_hash: raise KeyError(name)
                c.execute(self.account_table.insert().values(name=name, role=role, password_hash=password_hash,
                                                             disabled=int(bool(disabled)), created_at=now, updated_at=now))
                return
            values = {'updated_at': now}
            if role: values['role'] = role
            if password_hash: values['password_hash'] = password_hash
            if disabled is not None: values['disabled'] = int(bool(disabled))
            c.execute(self.account_table.update().where(self.account_table.c.name == name).values(**values))

    def delete_account(self, name):
        with self.engine.begin() as c:
            return c.execute(self.account_table.delete().where(self.account_table.c.name == name)).rowcount > 0

    def add(self, rows):
        with self.engine.begin() as c:
            watched = [dict(r._mapping) for r in c.execute(select(self.watch))]
            mmsis={r.get('mmsi') for r in rows if r.get('mmsi')}
            known = {r.mmsi: dict(r._mapping) for r in c.execute(select(self.identities).where(self.identities.c.mmsi.in_(mmsis)))} if mmsis else {}
            now = datetime.now(timezone.utc)
            for row in rows:
                values = {k: row.get(k) for k in ['received_at','source','sentence_type','status','mmsi','icao','latitude','longitude']}
                result = c.execute(self.events.insert().values(**values, payload=json.dumps(row, ensure_ascii=False)))
                row['id'] = result.inserted_primary_key[0]
                if row.get('status')!='ok' or row.get('sentence_type') not in ('VDM','VDO') or not row.get('mmsi'): continue
                mmsi=row['mmsi']; data=row.get('decoded') or {}
                previous=known.get(mmsi,{})
                imo=str(data.get('imo') or previous.get('imo') or '')
                msg_type=data.get('msg_type')
                if msg_type in (5,19,24):
                    shipname=str(data.get('shipname') or data.get('name') or '').strip(' @') or previous.get('shipname')
                    identity={'mmsi':mmsi,'imo':imo or None,'shipname':shipname or None}
                    c.execute(self.identities.delete().where(self.identities.c.mmsi==mmsi))
                    c.execute(self.identities.insert().values(**identity))
                    known[mmsi]=identity
                for target in watched:
                    by_mmsi=target['mmsi']==mmsi if target['mmsi'] else False
                    by_imo=target['imo']==imo if target['imo'] and imo else False
                    if not (by_mmsi or by_imo): continue
                    last=target['last_alert_at']
                    if last and now-datetime.fromisoformat(last)<timedelta(seconds=60): continue
                    stamp=now.isoformat();target['last_alert_at']=stamp
                    c.execute(self.watch.update().where(self.watch.c.id==target['id']).values(last_alert_at=stamp))
                    alert=dict(watch_id=target['id'],event_id=row['id'],received_at=row['received_at'],
                        source=row['source'],mmsi=mmsi,imo=imo or None,name=target['name'],
                        matched_by='MMSI' if by_mmsi else 'IMO')
                    alert['id']=c.execute(self.alerts.insert().values(**alert)).inserted_primary_key[0]
                    row.setdefault('watch_alerts',[]).append(alert)
        return rows

    def watchlist(self):
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(select(self.watch).order_by(self.watch.c.id.desc()))]

    def watch_save(self, item, watch_id=None):
        with self.engine.begin() as c:
            fields={'mmsi':item.get('mmsi') or None,'imo':item.get('imo') or None,
                    'name':item['name'],'notes':item.get('notes') or ''}
            checks=[self.watch.c[key]==value for key,value in fields.items() if key in ('mmsi','imo') and value]
            duplicates=[dict(r._mapping) for r in c.execute(select(self.watch).where(or_(*checks)))]
            duplicates=[r for r in duplicates if r['id']!=watch_id]
            if duplicates: raise WatchConflict(duplicates)
            stamp=datetime.now(timezone.utc).isoformat()
            if watch_id is None:
                result=c.execute(self.watch.insert().values(**fields,created_at=stamp,updated_at=stamp))
                watch_id=result.inserted_primary_key[0]
            else:
                result=c.execute(self.watch.update().where(self.watch.c.id==watch_id).values(**fields,updated_at=stamp,last_alert_at=None))
                if not result.rowcount: return None
            return dict(c.execute(select(self.watch).where(self.watch.c.id==watch_id)).one()._mapping)

    def watch_delete(self, watch_id):
        with self.engine.begin() as c:
            return bool(c.execute(self.watch.delete().where(self.watch.c.id==watch_id)).rowcount)

    def identity(self, mmsi):
        with self.engine.connect() as c:
            row=c.execute(select(self.identities).where(self.identities.c.mmsi==mmsi)).first()
            return dict(row._mapping) if row else None

    def recent_alerts(self, limit=100):
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(select(self.alerts).order_by(self.alerts.c.id.desc()).limit(limit))]

    def latest_position(self, mmsi):
        query=select(self.events).where(self.events.c.mmsi==mmsi,self.events.c.status=='ok',
            self.events.c.latitude.is_not(None),self.events.c.longitude.is_not(None)).order_by(self.events.c.id.desc()).limit(1)
        with self.engine.connect() as c:
            row=c.execute(query).first()
            return dict(json.loads(row.payload),id=row.id) if row else None

    def recent(self, limit=200, before=None, source=None, kind=None, mmsi=None, after=None, icao=None, simulated_of=None):
        query = select(self.events)
        if simulated_of is not None:     # only rows marked simulated, from these sources
            query = query.where(self.events.c.source.in_(simulated_of), self.events.c.payload.like('%"simulated": true%'))
        for col, value in [('source',source),('sentence_type',kind),('mmsi',mmsi),('icao',icao)]:
            if value: query = query.where(self.events.c[col] == value)
        if before: query = query.where(self.events.c.id < before)
        if after is not None: query = query.where(self.events.c.id > after)
        query = query.order_by(self.events.c.id.asc() if after is not None else self.events.c.id.desc()).limit(limit)
        with self.engine.connect() as c:
            return [dict(json.loads(r.payload), id=r.id) for r in c.execute(query)]

    def stats(self):
        with self.engine.connect() as c:
            statuses = dict(c.execute(select(self.events.c.status, func.count()).group_by(self.events.c.status)).all())
            kinds = dict(c.execute(select(self.events.c.sentence_type, func.count()).group_by(self.events.c.sentence_type)).all())
        return {'total': sum(statuses.values()), 'statuses': statuses, 'types': kinds}

    def save_job(self, job):
        with self.engine.begin() as c:
            c.execute(self.jobs.delete().where(self.jobs.c.id == job['id']))
            c.execute(self.jobs.insert().values(id=job['id'], payload=json.dumps(job, ensure_ascii=False)))

    def load_jobs(self):
        with self.engine.connect() as c: return [json.loads(r.payload) for r in c.execute(select(self.jobs))]

    def get_setting(self, key, default=None):
        with self.engine.connect() as c:
            row = c.execute(select(self.settings.c.value).where(self.settings.c.key == key)).first()
        return json.loads(row.value) if row else default

    def set_setting(self, key, value):
        with self.engine.begin() as c:
            c.execute(self.settings.delete().where(self.settings.c.key == key))
            c.execute(self.settings.insert().values(key=key, value=json.dumps(value)))

    def purge(self, cutoff, chunk=5000):
        """Delete events and watch alerts received before cutoff (ISO UTC); watchlist and identities stay."""
        stamp = cutoff.isoformat()
        events = 0
        while True:
            # Small transactions keep ingest writes from waiting on one long delete.
            with self.engine.begin() as c:
                ids = select(self.events.c.id).where(self.events.c.received_at < stamp).limit(chunk).scalar_subquery()
                deleted = c.execute(self.events.delete().where(self.events.c.id.in_(ids))).rowcount
            events += deleted
            if deleted < chunk: break
        with self.engine.begin() as c:
            alerts = c.execute(self.alerts.delete().where(self.alerts.c.received_at < stamp)).rowcount
        return {'events_deleted': events, 'alerts_deleted': alerts}

    def trim(self, max_rows, chunk=5000):
        """Keep at most max_rows events: delete the oldest (and their watch alerts). The hard cap on stored history."""
        with self.engine.connect() as c:
            extra = c.execute(select(func.count()).select_from(self.events)).scalar() - max_rows
        events = alerts = 0
        while extra > 0:
            with self.engine.begin() as c:
                ids = [r[0] for r in c.execute(select(self.events.c.id).order_by(self.events.c.id).limit(min(chunk, extra)))]
                if not ids: break
                alerts += c.execute(self.alerts.delete().where(self.alerts.c.event_id.in_(ids))).rowcount
                deleted = c.execute(self.events.delete().where(self.events.c.id.in_(ids))).rowcount
            events += deleted
            extra -= deleted
            if not deleted: break
        return {'events_deleted': events, 'alerts_deleted': alerts}

    def add_sample(self, at, payload):
        with self.engine.begin() as c:
            c.execute(self.samples.insert().values(at=at, payload=json.dumps(payload, separators=(',', ':'))))

    def samples_since(self, since):
        query = select(self.samples.c.at, self.samples.c.payload).where(self.samples.c.at >= since).order_by(self.samples.c.at)
        with self.engine.connect() as c:
            return [{'at': r.at, **json.loads(r.payload)} for r in c.execute(query)]

    def add_system_event(self, at, kind, subject, message):
        with self.engine.begin() as c:
            c.execute(self.system_events.insert().values(at=at, kind=kind, subject=subject[:120], message=message[:500]))

    def system_events_since(self, since, limit=500):
        query = (select(self.system_events).where(self.system_events.c.at >= since)
                 .order_by(self.system_events.c.id.desc()).limit(limit))
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(query)]

    def purge_system(self, samples_before, events_before):
        with self.engine.begin() as c:
            c.execute(self.samples.delete().where(self.samples.c.at < samples_before))
            c.execute(self.system_events.delete().where(self.system_events.c.at < events_before))

    def db_size(self):
        """Bytes the database takes on disk, and about how many history rows it holds (cheap to ask)."""
        with self.engine.connect() as c:
            if self.engine.dialect.name == 'postgresql':
                size = c.exec_driver_sql('SELECT pg_database_size(current_database())').scalar()
                rows = c.exec_driver_sql("SELECT reltuples::bigint FROM pg_class WHERE relname = 'events'").scalar()
                if rows is None or rows < 0: rows = c.execute(select(func.count()).select_from(self.events)).scalar()
                return {'bytes': int(size), 'rows': int(rows), 'rows_estimated': True}
            rows = c.execute(select(func.count()).select_from(self.events)).scalar()
        path = self.engine.url.database
        size = 0
        if path and path != ':memory:':
            import os
            size = sum(os.path.getsize(p) for p in (path, path + '-wal') if os.path.exists(p))
        return {'bytes': size, 'rows': int(rows), 'rows_estimated': False}

    def clear(self):
        """Remove stored events and import job metadata in one transaction; retain schema."""
        with self.engine.begin() as c:
            events = c.execute(self.events.delete()).rowcount
            jobs = c.execute(self.jobs.delete()).rowcount
            c.execute(self.alerts.delete())
            c.execute(self.identities.delete())
            c.execute(self.watch.update().values(last_alert_at=None))
        return {'events_deleted': events, 'jobs_deleted': jobs}
