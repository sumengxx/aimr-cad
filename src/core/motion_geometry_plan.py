"""Plan native geometry poses before Motion calculation, reusing analytical cases."""
import math
from pathlib import Path
from .workflow_runner import read, sha

CASES = {
    'six_bar_press': ('six_bar_press_20261030', 'six_bar_press.json', 'six_bar_press.sldasm'),
    'shaper': ('shaper_20261029', 'shaper_practice.json', 'shaper.sldasm'),
    'slider_crank': ('slider_crank_20261029', 'slider_crank_practice.json', 'slider_crank.sldasm'),
    'press_feed': ('press_feed_20261029', 'press_feed_practice.json', 'press_feed.sldasm'),
    'teaching_six_bar': ('teaching_six_bar_20261030', 'six_bar_press.json', 'teaching_six_bar.sldasm'),
}


def transform(angle, x, y):
    return dict(angle_rad=float(angle), x_m=float(x), y_m=float(y), z_m=0.)


def probe(component, local, expected):
    return dict(component=component, local_m=[float(local[0]), float(local[1]), 0.],
                expected_xy_m=[float(expected[0]), float(expected[1])])


def six_bar_pose(t, p):
    from .six_bar_press import state
    g = state(t, p); pts = g['points_m']
    transforms = {'ground': transform(0, 0, 0)}
    for name, angle, origin in [('left', g['beta_rad'], pts['A']),
        ('handle', g['alpha_rad'], pts['H']), ('right', g['gamma_rad'], pts['D']),
        ('rod', g['rod_angle_rad'], pts['Q']), ('ram', 0, pts['E'])]:
        transforms[name] = transform(angle, *origin)
    h = p['handle_extension_m']; b = p['b_m']; k = p['k_m']
    probes = [probe('left', [p['a_m'], 0], pts['P']), probe('handle', [h, 0], pts['P']),
        probe('handle', [h+b, 0], pts['C']), probe('right', [p['c_m'], 0], pts['C']),
        probe('handle', [h+k, 0], pts['Q']), probe('rod', [0, 0], pts['Q']),
        probe('rod', [p['rod_m'], 0], pts['E']), probe('ram', [0, 0], pts['E'])]
    return dict(time_s=t, transforms=transforms, point_probes=probes)


def shaper_pose(t, p):
    from .shaper_kinematics import state
    g = state(t, p)
    transforms = {'ground': transform(0, 0, 0), 'crank': transform(g['theta_rad'], 0, p['d_m']),
        'lever': transform(g['lever_angle_rad'], 0, 0),
        'block': transform(g['lever_angle_rad'], *g['B_m']),
        'rod': transform(g['rod_angle_rad'], *g['P_m']), 'ram': transform(0, *g['R_m'])}
    probes = [probe('crank', [p['r_m'], 0], g['B_m']), probe('block', [0, 0], g['B_m']),
        probe('lever', [p['lever_m'], 0], g['P_m']), probe('rod', [0, 0], g['P_m']),
        probe('rod', [p['rod_m'], 0], g['R_m']), probe('ram', [0, 0], g['R_m'])]
    return dict(time_s=t, transforms=transforms, point_probes=probes)


def slider_pose(t, p):
    from .slider_crank import position
    r=p['crank_radius_mm']/1000; l=p['rod_center_distance_mm']/1000
    angle=math.radians(p['initial_angle_deg'])+p['rpm']*2*math.pi/60*t
    b,c,beta=position(angle,r,l)
    ts={'base':transform(0,0,0),'crank':transform(angle,0,0),'rod':transform(beta,*b),'slider':transform(0,*c)}
    ts['rod']['z_m']=.016
    return dict(time_s=t,transforms=ts,point_probes=[probe('crank',[r,0],b),probe('rod',[0,0],b),probe('rod',[l,0],c),probe('slider',[0,0],c)])


def press_feed_pose(t,p):
    from .press_feed_kinematics import state
    g=state(t,p); press=g['press']; feed=g['feed']; sy=p['sheet_top_y_m']-p['sheet_thickness_m']
    ts={'ground':transform(0,0,0),'crank':transform(press['theta_rad'],0,0),
        'rod':transform(press['rod_angle_rad'],*press['A_m']),'punch':transform(0,*press['B_m']),
        'upper':transform(feed['roller_angle_rad'],-.1,p['sheet_top_y_m']+p['roller_radius_m']),
        'lower':transform(-feed['roller_angle_rad'],-.1,sy-p['roller_radius_m']),
        'stock':transform(0,-.3+feed['advance_m'],sy)}
    return dict(time_s=t,transforms=ts,point_probes=[probe('crank',[p['r_m'],0],press['A_m']),
        probe('rod',[0,0],press['A_m']),probe('rod',[p['l_m'],0],press['B_m']),probe('punch',[0,0],press['B_m']),
        probe('stock',[0,0],[-.3+feed['advance_m'],sy])])


def validate(plan):
    poses = plan['poses']; period = plan['period_s']; times = [p['time_s'] for p in poses]
    if len(poses) < 3 or abs(times[0]) > 1e-9 or abs(times[-1]-period) > 1e-9:
        raise ValueError('COMPLETE_CYCLE_ENDPOINTS_REQUIRED')
    if not all(math.isfinite(t) for t in times) or not all(b > a for a, b in zip(times, times[1:])):
        raise ValueError('STRICT_FINITE_TIME_GRID_REQUIRED')
    if not all(any(abs(t-c) < 1e-9 for t in times) for c in plan['critical_times_s']):
        raise ValueError('CRITICAL_POSE_MISSING')
    names = set(plan['components'])
    for pose in poses:
        if set(pose['transforms']) != names or not pose['point_probes']:
            raise ValueError('ALL_COMPONENTS_AND_POINT_PROBES_REQUIRED')
        values = [v for row in pose['transforms'].values() for v in row.values()]
        values += [v for row in pose['point_probes'] for v in row['local_m']+row['expected_xy_m']]
        for row in pose['point_probes']:
            if 'expected_xyz_m' in row:
                if len(row['expected_xyz_m']) != 3:raise ValueError('THREE_EXPECTED_COORDINATES_REQUIRED')
                values += row['expected_xyz_m']
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
            raise ValueError('FINITE_POSE_VALUES_REQUIRED')
    return plan


def prepare(root, case_id, native_dir=None):
    root = Path(root).resolve()
    folder, example, assembly = CASES[case_id]
    output = root/'output/motion_practice'/folder
    native = Path(native_dir).resolve() if native_dir else output/'native'
    if not native.is_relative_to(root):
        raise ValueError('NATIVE_DIRECTORY_OUTSIDE_PROJECT')
    params = root/'examples'/example; document=read(params); p = document.get('parameters',document)
    parts = {file.stem.lower(): str(file) for file in native.iterdir() if file.suffix.lower() == '.sldprt'}
    period = p.get('duration_s',p.get('period_s'))
    if case_id in ('six_bar_press','teaching_six_bar'):critical=[0.,period/2,period]
    elif case_id=='shaper':critical=[0.,p['cutting_time_s'],period]
    elif case_id=='slider_crank':critical=[0.,period]+[((q-math.radians(p['initial_angle_deg']))%(2*math.pi))/(p['rpm']*2*math.pi/60) for q in (0,math.pi)]
    else:
        critical=[0.,period]+[cycle*p['period_s']+q/p['omega_rad_s'] for cycle in range(p['cycles']) for q in (p['feed_start_rad'],p['feed_end_rad'],p['top_phase_rad'])]
    count=40*int(p.get('cycles',1));times = sorted(set([period*i/count for i in range(count+1)]+critical))
    if case_id=='teaching_six_bar':
        from .teaching_six_bar import pose, attachments, collision_rules
        fn=pose
    else:
        fn = {'six_bar_press':six_bar_pose,'shaper':shaper_pose,'slider_crank':slider_pose,'press_feed':press_feed_pose}[case_id]
    extra={}
    if case_id=='teaching_six_bar':
        state_path=output/'engineering_state.json'; state=read(state_path)
        if state['stage']!='completed_teaching_native_geometry':raise ValueError('TEACHING_NATIVE_GEOMETRY_NOT_COMPLETE')
        aliases=state['assembly']['inspection']['component_instances']
        parts={name:state['parts'][name]['path'] for name in ('ground','left','handle','right','rod','ram')}
        parts.update({alias:state['parts'][spec['part']]['path'] for alias,spec in attachments().items()})
        parts['hand_envelope']=state['parts']['hand_envelope']['path']
        extra=dict(component_instances=aliases,reference_components={'hand_envelope':parts['hand_envelope']},
                   intentional_interference_rules=collision_rules(),assembly_component_count=21)
    inputs = [native/assembly, params, *map(Path, parts.values())]
    sources = [file for directory in ('src', 'tests', 'tools') for file in (root/directory).rglob('*')
               if file.is_file() and file.suffix in ('.py', '.cs')]
    plan = dict(schema_version=1, case_id=case_id, case_output=str(output), assembly=str(native/assembly),
        native_dir=str(native), components=parts, parameters=str(params),
        period_s=period, critical_times_s=critical, poses=[fn(t, p) for t in times],
        fixed_component='base' if case_id=='slider_crank' else 'ground',
        intentional_process_pairs=[['punch','stock']] if case_id=='press_feed' else [],
        position_tolerance_mm=.02, positive_control=dict(component={'slider_crank':'slider','press_feed':'punch'}.get(case_id,'ram'),
             shift_m=[.018, 0, 0] if case_id in ('six_bar_press','press_feed','teaching_six_bar') else [0, .020, 0]),
        bindings={str(file):sha(file) for file in inputs}, source_bindings={str(file):sha(file) for file in sources},
        purpose='geometry_preflight_before_calculate', collision_scope='discrete_poses_not_continuous')
    plan.update(extra)
    if case_id=='teaching_six_bar':plan['bindings'][str(state_path)]=sha(state_path)
    return validate(plan)
