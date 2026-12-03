#!/usr/bin/env python3
"""Bounded extraction/projection worker; paths only on argv, no document output."""
import json
import os
from pathlib import Path
import resource
import sys
os.umask(0o077)
resource.setrlimit(resource.RLIMIT_CPU,(25,25))
resource.setrlimit(resource.RLIMIT_AS,(768*1024*1024,768*1024*1024))
resource.setrlimit(resource.RLIMIT_FSIZE,(12*1024*1024,12*1024*1024))
resource.setrlimit(resource.RLIMIT_NOFILE,(96,96))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from manufacturer_documents import extract_word,DocumentError
from manufacturer_review import project

def run():
    config=json.loads(Path(sys.argv[1]).read_text())
    output=Path(sys.argv[2])
    try:
        extracted=extract_word(config['path'],config['filename'],config['private'],config['converter'],config.get('converter_config'))
        plan,rows=project(extracted,config['filename'],config['sha256'])
        data={'extracted':extracted,'plan':plan,'rows':rows}
    except DocumentError as error:data={'error':str(error)}
    except Exception:data={'error':'Extraction could not finish. Check the Word table layout or use a corrected .docx copy.'}
    output.write_text(json.dumps(data,ensure_ascii=False));output.chmod(0o600)

if __name__=='__main__':run()
