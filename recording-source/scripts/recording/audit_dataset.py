"""Read-only consistency audit of local LeRobot v3 datasets (optionally decode videos)."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
import pyarrow.parquet as pq


def audit(root, decode=False):
    from lerobot.datasets.io_utils import load_info
    result = dict(dataset=root.name, errors=[], warnings=[], videos=[], episodes=[])
    def check(condition, message):
        if not condition: result['errors'].append(message)
    info = json.loads((root/'meta/info.json').read_text())
    load_info(root)
    result.update(total_episodes=info['total_episodes'], total_frames=info['total_frames'], fps=info['fps'])
    if not info['total_episodes']:
        result['warnings'].append('Empty dataset: no saved demonstrations')
        return result
    episodes = pd.read_parquet(root/'meta/episodes').sort_values('episode_index')
    data = pd.read_parquet(root/'data').sort_values('index')
    tasks = pd.read_parquet(root/'meta/tasks.parquet')
    task_by_id = {int(row.task_index): str(name) for name,row in tasks.iterrows()}
    result['tasks'] = task_by_id
    check(episodes.episode_index.tolist()==list(range(info['total_episodes'])), 'Episode indices/count mismatch')
    check(len(data)==info['total_frames']==int(episodes.length.sum()), 'Frame totals mismatch')
    check(data['index'].tolist()==list(range(len(data))), 'Global frame index gap/duplicate')
    check(set(data.task_index)<=set(task_by_id), 'Unknown task indices')
    for key in ('action','observation.state'):
        values=np.stack(data[key])
        check(values.shape==(len(data),info['features'][key]['shape'][0]), f'{key} shape mismatch')
        check(np.isfinite(values).all(),f'{key} contains nonfinite values')
        result[key]={'min':values.min(axis=0).tolist(),'max':values.max(axis=0).tolist()}
    segment_path=root/'meta/segments.json'
    segments={}
    if segment_path.exists():
        meta=json.loads(segment_path.read_text())
        for entry in meta.get('episodes',[meta]):
            index=entry['episode_index']
            check(index not in segments,f'Duplicate segment metadata: {index}')
            segments[index]=entry['segments']
    missing=[]
    video_expectations={}
    for _,ep in episodes.iterrows():
        index=int(ep.episode_index); rows=data[data.episode_index==index].sort_values('frame_index'); n=len(rows)
        check(n==int(ep.length),f'Episode {index}: length mismatch')
        check(rows.frame_index.tolist()==list(range(n)),f'Episode {index}: frame index gap')
        check(np.allclose(rows.timestamp,np.arange(n)/info['fps'],atol=1e-4),f'Episode {index}: timestamps inconsistent with FPS')
        check(rows['index'].tolist()==list(range(int(ep.dataset_from_index),int(ep.dataset_to_index))),f'Episode {index}: data offsets wrong')
        runs=[]
        for pos, task_id in enumerate(rows.task_index):
            if not runs or task_id!=runs[-1]['task_id']:
                if runs: runs[-1]['end']=pos
                runs.append({'start':pos,'task_id':int(task_id),'task':task_by_id[int(task_id)]})
        if runs:runs[-1]['end']=n
        result['episodes'].append({'index':index,'frames':n,'seconds':n/info['fps'],'task_runs':runs,'has_segments':index in segments})
        if index in segments:
            prev=0
            for seg in segments[index]:
                a,b=seg['start_frame'],seg['end_frame_exclusive']
                check(a==prev and a<b<=n,f'Episode {index}: invalid segment bounds')
                ids=rows.iloc[a:b].task_index.unique()
                check(len(ids)==1 and task_by_id.get(int(ids[0]))==seg['prompt'],f'Episode {index}: segment task disagrees with frames')
                prev=b
            check(prev==n,f'Episode {index}: segments do not cover every frame')
        else:missing.append(index)
        for key,feature in info['features'].items():
            if feature['dtype']!='video':continue
            prefix=f'videos/{key}/'
            path=root/info['video_path'].format(video_key=key,chunk_index=int(ep[prefix+'chunk_index']),file_index=int(ep[prefix+'file_index']))
            a,b=float(ep[prefix+'from_timestamp']),float(ep[prefix+'to_timestamp'])
            check(a>=0 and abs((b-a)*info['fps']-n)<.1,f'Episode {index}: video timing mismatch for {key}')
            expected=video_expectations.setdefault(path,{'ranges':[],'shape':feature['shape']})
            expected['ranges'].append((a,b,index))
    if missing:result['warnings'].append(f'Episodes without segment metadata: {missing}')
    check(set(segments)<=set(episodes.episode_index), 'Segment metadata refers to missing episode')
    import av
    for path,expected in video_expectations.items():
        video={'path':str(path.relative_to(root))}
        try:
            with av.open(str(path)) as container:
                stream=container.streams.video[0];stream.thread_count=2
                video.update(width=stream.width,height=stream.height,codec=stream.codec_context.name,header_frames=stream.frames,fps=float(stream.average_rate))
                check([stream.height,stream.width,3]==expected['shape'],f'{path.name}: resolution mismatch')
                check(abs(float(stream.average_rate)-info['fps'])<.01,f'{path.name}: FPS mismatch')
                ranges=sorted(expected['ranges'])
                for previous,current in zip(ranges,ranges[1:]):
                    check(current[0]>=previous[1]-.001,f'{path}: overlapping video episode ranges')
                required=round(max(b for a,b,i in ranges)*info['fps'])
                if decode:
                    count=0;last=None
                    for frame in container.decode(video=0):
                        check(last is None or frame.pts>last,f'{path}: non-increasing video PTS')
                        last=frame.pts;count+=1
                    video['decoded_frames']=count
                    check(count>=required,f'{path}: decoded {count}, needs {required} frames')
                else:
                    check(stream.frames>=required,f'{path}: header has {stream.frames}, needs {required} frames')
                video['required_frames']=required
        except Exception as exc:result['errors'].append(f'{path}: {exc}')
        result['videos'].append(video)
        print(f"VIDEO {root.name}: {len(result['videos'])}/{len(video_expectations)}",flush=True)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('root',type=Path);p.add_argument('--decode',action='store_true');p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    results=[]
    for root in sorted(args.root.iterdir()):
        if not (root/'meta/info.json').exists():continue
        try:results.append(audit(root,args.decode))
        except Exception as exc:results.append({'dataset':root.name,'errors':[str(exc)]})
        args.output.write_text(json.dumps(results,ensure_ascii=False,indent=2))
        r=results[-1];print('RESULT',r['dataset'],'errors',len(r['errors']),'warnings',r.get('warnings',[]),flush=True)
