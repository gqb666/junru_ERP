"""Content pins for reviewed offline entry points. This repository contains no vendor script."""
from pathlib import Path
import hashlib

ENTRIES={
    "workbook":("xlsx","scripts/verify_workbook.py",
          "968f150f5c5643d2d0c74c86ef76146816d8f7cd097217617ffbb67d2b741e07"),
    "ad":("1688-ads-plan-monitor","scripts/make_monitor_xlsx.py",
          "916e36a5ddf28801c34132fd672d5868e267989358f3033de9458f334d6478f4"),
    "inquiry":("1688-daily-new-inquiry-customers","scripts/cross_check_new_customers.py",
          "76bdb4e8321772ee7d5615f190009d063e87b9dfbc1aa3fbb891f549048a9cd8"),
}

def validated(key,data):
    return key in ENTRIES and hashlib.sha256(data).hexdigest()==ENTRIES[key][2]

def checked(directory,key):
    path=Path(directory)/(key+".py")
    if key not in ENTRIES or path.is_symlink() or not path.is_file() or not validated(key,path.read_bytes()):
        raise ValueError("Unexpected offline entry")
    return path