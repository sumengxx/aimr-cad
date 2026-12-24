"""Explicit engineering choices for the low-load teaching variant, in millimetres."""
import math
from .motion_geometry_plan import six_bar_pose, probe

# parent, local X, pin tip Z, disc OD. These are design choices, not drawing facts.
PIVOTS = {
    'a': ('ground', 0., -23.8, 18.), 'd': ('ground', 240., .2, 18.),
    'p': ('left', 240., -11.8, 10.), 'c': ('handle', 270., .2, 10.),
    'q': ('handle', 243., 12.2, 10.), 'e': ('rod', 160., 28.2, 10.),
    'grip': ('handle', 0., 105.2, 12.),
}


def attachments():
    rows = {}
    for key, (parent, x, z, diameter) in PIVOTS.items():
        rows['disc_'+key] = dict(parent=parent, x_mm=x, z_mm=z, part='disc_'+str(int(diameter)))
        rows['screw_'+key] = dict(parent=parent, x_mm=x, z_mm=z+1., part='screw_m3x8')
    rows['grip'] = dict(parent='handle', x_mm=0., z_mm=50., part='grip')
    return rows


def pose(t, parameters, include_hand=True):
    expected = dict(a_m=.240, b_m=.090, c_m=.260, d_m=.240, k_m=.063,
                    rod_m=.160, handle_extension_m=.180, slider_x_m=.115)
    if any(abs(parameters[key]-value) > 1e-12 for key, value in expected.items()):
        raise ValueError('TEACHING_HARDWARE_BOUND_TO_VERIFIED_SIX_BAR_DIMENSIONS')
    row = six_bar_pose(t, parameters)
    extra = attachments()
    if include_hand:
        extra['hand_envelope'] = dict(parent='handle', x_mm=0., z_mm=45., part='hand_envelope')
    for name, spec in extra.items():
        parent = row['transforms'][spec['parent']]; angle = parent['angle_rad']
        x = parent['x_m']+spec['x_mm']/1000*math.cos(angle)
        y = parent['y_m']+spec['x_mm']/1000*math.sin(angle)
        row['transforms'][name] = dict(angle_rad=angle, x_m=x, y_m=y, z_m=spec['z_mm']/1000)
        row['point_probes'].append(probe(name, [0, 0], [x, y]))
    for point in row['point_probes']:
        point['expected_xyz_m'] = point['expected_xy_m']+[row['transforms'][point['component']]['z_m']]
    return row


def volume(name, original_volume=None):
    pi = math.pi; hole = pi*1.25**2*9
    if name == 'ground':
        return original_volume+270000+10500+pi*36*.4+pi*64*44-2*hole
    if name == 'left':
        return original_volume-pi*9*3.8+pi*16*6-hole
    if name == 'handle':
        return original_volume-pi*9*4.6+pi*16*24-2*hole+pi*25*62+pi*16*55.2-hole
    if name == 'right':
        return original_volume-240
    if name == 'rod':
        return original_volume-pi*9*1.8+pi*16*6-hole
    if name == 'ram':
        return original_volume
    if name.startswith('disc_'):
        return pi*((float(name.split('_')[1])/2)**2-1.7**2)
    if name == 'screw_m3x8':
        return pi*(1.5**2*8+2.75**2*2)-3*math.sqrt(3)
    if name == 'grip':
        return pi*(12.5**2-4.1**2)*55
    if name == 'hand_envelope':
        return pi*30**2*65
    raise KeyError(name)


def interval_difference(outer, inner):
    if outer[0] > outer[1] or inner[0] > inner[1]:
        raise ValueError('ORDERED_LIMITS_REQUIRED')
    return [outer[0]-inner[1], outer[1]-inner[0]]


def fits():
    rows = []
    for name, outer, inner, units in [
        ('12 mm pivot diametral clearance', [12.18, 12.22], [11.98, 12.00], 'mm'),
        ('6 mm pivot diametral clearance', [6.18, 6.22], [5.98, 6.00], 'mm'),
        ('6 mm link axial endplay', [6.18, 6.22], [5.98, 6.02], 'mm'),
        ('10 mm ram axial endplay', [10.18, 10.22], [9.98, 10.02], 'mm'),
        ('grip diametral clearance', [8.18, 8.22], [7.98, 8.00], 'mm'),
        ('grip axial endplay', [55.17, 55.23], [54.95, 55.05], 'mm'),
        ('M3 screw engagement', [7.9, 8.1], [.95, 1.05], 'mm'),
    ]:
        gap = interval_difference(outer, inner)
        rows.append(dict(name=name, outer_limits=outer, inner_limits=inner, range=gap,
                         units=units, passes=gap[0] > 0, basis='explicit_design_tolerances'))
    engagement = rows[-1]['range']
    bottom = interval_difference([7.9, 8.1], engagement)
    rows.append(dict(name='thread bottom clearance', range=bottom, units='mm', passes=bottom[0] > 0,
                     basis='8 mm full thread depth minus engagement; not thread strength'))
    return dict(status='passed_design_interval_checks' if all(r['passes'] for r in rows) else 'rejected',
                checks=rows, manufacturing_accepted=False, standard_fit_designation=None)


def collision_rules():
    thread_volume = math.pi*(1.5**2-1.25**2)*7
    rows = [dict(components=['screw_'+key, parent], min_mm3=thread_volume-.02,
                 max_mm3=thread_volume+.02, required=True, kind='nominal_thread_envelope')
            for key, (parent, _, _, _) in PIVOTS.items()]
    rows += [dict(components=['hand_envelope', other], min_mm3=0., max_mm3=1e9,
                  required=False, kind='hand_contact_with_own_grip')
             for other in ['handle', 'grip', 'disc_grip', 'screw_grip']]
    return rows
