"""Check two saved stationary captures; export actual detected-person pairs.

Never connects to Pi or writes input files. Visual box/label/raw review remains
explicitly pending until the returned pairs are opened and compared.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[1]


def load_checker():
    spec=importlib.util.spec_from_file_location('person_video_checker',ROOT/'scripts/Inspect-RawVideoBench.py')
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def usb_identity(device):
    keys=('idVendor','idProduct','manufacturer','product','serial','usb_device')
    if not device or not all(device.get(k) for k in ('idVendor','idProduct','usb_device')):
        return None
    return {k:device.get(k) for k in keys}


def usb_events(evidence,manifest):
    events=[]
    for line in evidence.get('kernel_after',{}).get('stdout','').splitlines():
        match=re.search(r'(\S+) (tty(?:USB|ACM)\d+): failed set request (0x[0-9a-fA-F]+) status: (-?\d+)',line)
        if not match:
            continue
        driver,tty,request,status=match.groups()
        port='/dev/'+tty
        role=next((role for role,key in [('rplidar','lidar_port'),('tfmini','tfmini_port')]
                   if manifest.get('settings',{}).get(key)==port),'unmapped')
        before=evidence.get('usb_before',{}).get('serial_devices',{}).get(tty,{})
        after=evidence.get('usb_after',{}).get('serial_devices',{}).get(tty,{})
        events.append({'line':line,'driver':driver,'port':port,'request':request,'status':int(status),
                       'logged_sensor_role':role,'usb_before':usb_identity(before),'usb_after':usb_identity(after)})
    return events


def inspect_sequence(folder):
    folder=folder.resolve()
    if not folder.is_relative_to((ROOT/'data').resolve()):
        raise ValueError('Sequence input must be under repository data/')
    sequence=json.loads((folder/'sequence.json').read_text())
    transaction=sequence['transaction_id']
    if not re.fullmatch(r'\d{8}_\d{6}_\d{6}',transaction) or folder.name!=transaction:
        raise ValueError('Invalid sequence transaction ID/directory')
    checker=load_checker()
    report={'transaction_id':transaction,'sequence':sequence,'runs':[],
            'visual_review':'Pending: actual person presence, annotated green box/person label and clean matching raw frames must be viewed.'}
    for run in sequence.get('runs',[]):
        run_id=run.get('run_id')
        if not run_id or not re.fullmatch(r'\d{8}_\d{6}_\d{6}',run_id):
            continue
        directory=folder/run_id
        evidence=json.loads((directory/'bench_evidence.json').read_text())
        manifest=json.loads((directory/(run_id+'_run_info.json')).read_text())
        lidar_tty=Path(manifest['settings']['lidar_port']).name
        lidar_identity=usb_identity(evidence.get('usb_before',{}).get('serial_devices',{}).get(lidar_tty))
        base={'label':run['label'],'run_id':run_id,'usb_events':usb_events(evidence,manifest),
              'lidar_usb_identity':lidar_identity,'lidar_port':manifest['settings']['lidar_port']}
        try:
            exit_code=checker.inspect_run(directory,directory/(run_id+'_sha256.txt'))
            machine=json.loads((ROOT/'outputs/raw_video_bench'/run_id/'comparison.json').read_text())
        except (OSError,ValueError,KeyError,TypeError,IndexError,AttributeError) as exc:
            report['runs'].append(dict(base,file_power_sensor_checks_passed=False,
                                      inspection_error=type(exc).__name__+': '+str(exc)))
            continue
        persons=[]
        with (directory/manifest['files']['camera']).open(encoding='utf-8') as stream:
            for line_no,line in enumerate(stream,1):
                row=json.loads(line)
                if any(d.get('class')=='person' for d in row.get('detections',[])):
                    persons.append({'frame_index':row['frame_index'],'source_line':line_no})
        selected={persons[i]['frame_index'] for i in (0,len(persons)//2,len(persons)-1)} if persons else set()
        previews={}
        if selected and machine['machine_checks_passed']:
            output=ROOT/'outputs/raw_video_bench'/run_id
            for role,name in [('raw',manifest['raw_video']),('annotated',manifest['video'])]:
                previews[role]=checker.save_preview_frames(directory/name,selected,output,role)
        report['runs'].append(dict(base,**{'frame_count':machine['streams']['camera']['records'],
                               'file_power_sensor_checks_passed':exit_code==0 and machine['bench_checks_passed_except_visual_review'],
                               'person_detection_frame_count':len(persons),'selected_person_frames':sorted(selected),
                               'person_previews':previews,
                               'sensor_counts':{n:v['records'] for n,v in machine['streams'].items()},
                               'kernel_query':evidence['kernel_after'],'power':machine['bench_diagnostics']}))
    by_label={r['label']:r for r in report['runs']}
    first,second=by_label.get('first',{}),by_label.get('reopen',{})
    timeout_in_first=any(e['status']==-110 for e in first.get('usb_events',[]))
    same_device=bool(first.get('lidar_usb_identity') and first.get('lidar_usb_identity')==second.get('lidar_usb_identity'))
    both_ok=len(by_label)==2 and all(r['file_power_sensor_checks_passed'] for r in report['runs'])
    report['checks']={'two_complete_captures':both_ok,
                      'person_detected_in_first_capture':first.get('person_detection_frame_count',0)>0,
                      'rplidar_usb_identity_available_and_same':same_device}
    if timeout_in_first and both_ok and same_device:
        report['reopen_finding']='The next 30-second capture succeeded with the same mapped RPLIDAR USB device after the first timeout. This does not prove the cause is fixed or future reopen reliability.'
    elif both_ok:
        report['reopen_finding']='Both captures completed. If the first close had no timeout, recovery after that error was not reproduced; missing device identity also limits attribution.'
    else:
        report['reopen_finding']='Next-run success is not established; inspect the preserved first/follow-up diagnostics. No retry is implied.'
    report['checks_passed_except_visual_review']=all(report['checks'].values())
    output=ROOT/'outputs/person_restart'/transaction/'person_restart_summary.json'
    if output.is_symlink() or not output.resolve().is_relative_to((ROOT/'outputs').resolve()):
        raise ValueError('Report escaped outputs/')
    if subprocess.run(['git','-C',str(ROOT),'check-ignore','-q','--no-index',str(output)]).returncode:
        raise ValueError('Report is not ignored')
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps({'checks':report['checks'],'report':str(output),'reopen_finding':report['reopen_finding'],
                      'visual_review':report['visual_review']},indent=2))
    return 0 if report['checks_passed_except_visual_review'] else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sequence-dir',type=Path,required=True)
    args=parser.parse_args()
    try:
        raise SystemExit(inspect_sequence(args.sequence_dir))
    except (OSError,ValueError,KeyError,TypeError,IndexError,AttributeError) as exc:
        parser.exit(2,f'error: {exc}\n')
