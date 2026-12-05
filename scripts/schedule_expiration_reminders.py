#!/usr/bin/env python3
"""Repeatable local planning command. No delivery switch, daemon or external requests."""
import os,sys,json,argparse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED','1');os.environ.setdefault('SFI_DATABASE_URI','sqlite://')
from scripts.manufacturer_local import create_app
from manufacturer_import import private_path
from api.sfi_imports import transaction
from expiration_tracking import event


def schedule(database,configuration):
    database=private_path(database);configuration=private_path(configuration)
    if not database.is_file() or not configuration.is_file():raise ValueError('Prepared private database and configuration required')
    cfg=json.loads(configuration.read_text())
    if cfg.get('expiration_reminders_enabled') is not True:raise ValueError('Explicit private reminder planning opt-in required')
    app=create_app('sqlite:///'+str(database),cfg)
    with app.app_context(), transaction() as s:
        event(s,'scheduler_run',{}, {},'Explicit local scheduling command; delivery disabled')
    print(json.dumps(dict(planning_complete=True,live_delivery=False)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',required=True,type=Path);p.add_argument('--configuration',required=True,type=Path)
    a=p.parse_args();schedule(a.database,a.configuration)
