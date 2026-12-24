"""Assemble the verified six-bar evidence, diagrams, report and native delivery."""
import hashlib
import json
import math
from pathlib import Path
import sys
import zipfile
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from core.six_bar_press import geometry, root, unit_output_statics

OUT = ROOT / 'output/motion_practice/six_bar_press_20261030'
SOURCES = ['src/core/six_bar_press.py', 'tests/test_six_bar_press.py',
           'tools/prepare_six_bar_press.py', 'tools/build_six_bar_press_live.py',
           'tools/six_bar_motion.cs', 'tools/verify_six_bar_motion.py',
           'tools/repair_six_bar_clearance_live.py', 'tools/finalize_six_bar_press.py']


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def latest(pattern, stage):
    matches = [(p, read(p)) for p in sorted(OUT.glob(pattern))]
    return next((p, n) for p, n in reversed(matches) if n.get('stage') == stage)


def elapsed(state):
    start = state.get('started_at_utc', state.get('started_at'))
    end = state.get('finished_at_utc', state.get('finished_at'))
    return (datetime.fromisoformat(end.replace('Z', '+00:00')) -
            datetime.fromisoformat(start.replace('Z', '+00:00'))).total_seconds()


def diagrams(p):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    fig, axes = plt.subplots(1, 2, figsize=(12, 6))
    for ax, alpha, title in zip(axes, [p['alpha0_rad'], p['alpha_dead_rad']],
                               ['Start of stroke', 'Bottom dead centre']):
        points = {k: np.asarray(v)*1000 for k, v in geometry(alpha, p)['points_m'].items()}
        for keys, colour, label in [('AP', '#c69b14', 'Left rocker'), ('HC', '#8847ad', 'Handle'),
                                   ('DC', '#d1aa28', 'Right rocker'), ('QE', '#287cb6', 'Output rod')]:
            a, b = (points[k] for k in keys)
            ax.plot([a[0], b[0]], [a[1], b[1]], color=colour, lw=5, label=label)
        e = points['E']
        ax.plot([e[0], e[0]], [e[1], e[1]-p['tool_length_m']*1000], color='#d25b85', lw=7, label='Ram')
        ax.axvline(p['slider_x_m']*1000, ls=':', color='#a0a0a0', lw=1)
        for k, v in points.items():
            ax.plot(*v, 'o', color='white', mec='#303030', ms=5)
            ax.annotate(k, v, xytext=(5, 5), textcoords='offset points', fontsize=10)
        ax.plot([0, p['d_m']*1000], [0, 0], color='#555555', lw=2)
        ax.set(xlim=(-120, 280), ylim=(-40, 430), aspect='equal', title=title, xlabel='X (mm)', ylabel='Y (mm)')
        ax.grid(alpha=.15)
    axes[0].legend(fontsize=8, loc='upper left')
    fig.suptitle('Independent schematic — same joints and dimensions as native assembly')
    fig.tight_layout()
    fig.savefig(OUT/'mechanism_labelled.png', dpi=160)
    plt.close(fig)
    lifts = np.linspace(.1, 5, 160)
    gains = []
    for lift in lifts:
        alpha = root(lambda a: geometry(a, p)['y_m']-p['y_bottom_m']-lift/1000,
                     p['alpha0_rad'], p['alpha_dead_rad'])
        gains.append(1/unit_output_statics(alpha, p)['hand_force_per_output'])
    fig, ax = plt.subplots(figsize=(8, 4.5))
    ax.plot(lifts, gains, color='#8847ad')
    ax.scatter([1], [11.931326802714425], color='#c85d48', zorder=3)
    ax.annotate('1 mm above bottom: 11.9313', (1, 11.931326802714425), xytext=(1.5, 18),
                arrowprops={'arrowstyle': '->', 'color': '#777777'})
    ax.set(xlabel='Ram lift above bottom (mm)', ylabel='Ideal output force / downward hand force',
           title='Ideal quasistatic transmission — finite positions only')
    ax.grid(alpha=.2)
    fig.tight_layout()
    fig.savefig(OUT/'ideal_force_gain.png', dpi=170)
    plt.close(fig)


def main():
    read_path, final = latest('motion_read_*_state.json', 'completed_read')
    frame_path = OUT/'motion_frames_20261030_001017_state.json'
    frames = read(frame_path)  # accepted edge-lined display; colour trials were rejected
    sweep_path, sweep = latest('motion_sweep_*_state.json', 'completed_sweep')
    repair_path, repair = latest('clearance_repair_*/state.json', 'completed_clearance_repair')
    compare_path = read_path.with_name(read_path.stem+'_comparison.json')
    compare = read(compare_path)
    animation = read(OUT/'animation_receipt.json')
    session = read(OUT/'final_session_receipt.json')
    tests = read(OUT/'offline_test_receipt.json')
    plan = read(ROOT/'examples/six_bar_press.json')
    p = plan['parameters']
    native = {f.name.lower(): sha(f) for f in (OUT/'native').iterdir()
              if f.suffix.lower() in ('.sldprt', '.sldasm')}
    assert len(native) == 7
    assert native['six_bar_press.sldasm'] == final['assembly_sha256'] == final['assembly_before_sha256'] == frames['assembly_sha256']
    assert compare['status'] == 'passed' and compare['state_sha256'] == sha(read_path)
    assert compare['assembly_sha256'] == final['assembly_sha256']
    assert final['active_motor_count'] == 1 and final['study_type'] == 4 and len(final['time_s']) == 201
    assert final['assembly_health']['mate_count'] == 12 and not final['guard_retained']
    assert len(final['native_part_health']) == 6
    assert all(r['solid_bodies'] == 1 and r['body_check2'] == 0 and r['health']['healthy']
               for r in final['native_part_health'])
    assert sweep['interference_sample_count'] == 21 and all(r['count'] == 0 for r in sweep['interference_samples'])
    assert sweep['interference_positive_control']['count'] > 0
    for state in (sweep, frames, final):
        frozen_parts = {Path(k).name.lower(): v for k, v in state['frozen_files'].items()
                        if Path(k).suffix.lower() == '.sldprt'}
        assert len(frozen_parts) == 6 and all(native[k] == v for k, v in frozen_parts.items())
    assert animation['status'] == 'passed' and animation['native_frame_count'] == 51 and animation['encoded_frames'] == 50
    assert all(sha(OUT/'native_frames_camera'/name) == digest for name, digest in animation['native_frame_hashes'].items())
    assert tests['returncode'] == 0 and tests['tests_run'] == 5
    assert session['guards_clear'] and session['kernel_lock_verified'] and session['worker_processes'] == []
    assert sha(OUT/'source.jpeg') == plan['source']['sha256']
    assert all(sha(ROOT/name) == final['frozen_files'][str(ROOT/name)] for name in SOURCES)
    diagrams(p)
    bindings = {name: dict(sha256=sha(ROOT/name), physical_lines=len((ROOT/name).read_text(encoding='utf-8').splitlines()))
                for name in SOURCES}
    write(OUT/'delivery_source_binding.json', bindings)
    refined = read(OUT/'refined_comparison.json')
    rows = '\n'.join(f"| {i+1} | {r['parameters']['rod_m']*1000:.1f} | {r['parameters']['k_m']*1000:.1f} | {r['parameters']['slider_x_m']*1000:.1f} | {r['stroke_mm']:.6f} | {r['force_gain_at_1mm']:.6f} |"
                     for i, r in enumerate(refined))
    timing = dict(initial_geometry_worker_s=elapsed(read(OUT/'build_state.json')),
                  original_calculate_worker_s=elapsed(read(OUT/'motion_calculate_20261029_171824_state.json')),
                  successful_clearance_repair_worker_s=elapsed(repair), sweep_worker_s=elapsed(sweep),
                  accepted_frames_worker_s=elapsed(frames), final_read_worker_s=elapsed(final),
                  pure_native_api_time='not_measured', drawing_read_time='not_measured', total_task_time='not_measured')
    receipt = dict(status='completed_kinematic_design_with_sampled_geometry_validation',
        engineering_load_capacity_accepted=False, m4_overall='in_progress', source_sha256=plan['source']['sha256'],
        final_read=read_path.name, frames=frame_path.name, sweep=sweep_path.name,
        repair=str(repair_path.relative_to(OUT)), assembly_sha256=final['assembly_sha256'], native_files=native,
        stroke_mm=compare['native_stroke_mm'], bottom_deadcentre_deg=math.degrees(p['alpha_dead_rad']),
        ideal_gain_at_1mm=refined[0]['force_gain_at_1mm'], curve_comparison=compare_path.name,
        interference_poses=21, continuous_collision='not_performed', native_frames=51,
        final_session='final_session_receipt.json', timing=timing,
        task_specific_code_files=len(bindings), task_specific_physical_lines=sum(r['physical_lines'] for r in bindings.values()),
        source_binding='delivery_source_binding.json', updated_utc=datetime.now(timezone.utc).isoformat())
    write(OUT/'FINAL_RECEIPT.json', receipt)
    report = f'''# 六杆压力机：设计与运动验证

2026-10-30。状态：运动学设计、单位载荷离线传力及21姿态几何检查通过。承载和制造未验，M4整体仍在进行。

## 来源与设计身份

原图仅给出拓扑，未给尺寸、速度或载荷。保留机架、左摇杆、三铰点操作杆、右摇杆、输出连杆、竖直冲头共6构件；6R+1P，F=3×5−2×7=1。紫色操作杆摆角是输入，两侧为摇杆，不宣称整周旋转曲柄压力机。本例所有尺寸均为明确的设计选择，不是按图片比例推测的图纸尺寸。来源SHA256：`{plan['source']['sha256']}`。

![构件与铰点标注](mechanism_labelled.png)

这张图是独立计算示意；原生装配和动画另存。A、D固定；AP=240、PC=90、DC=260、AD=240、PQ=63、QE=160、PH=180 mm；滑道X=115 mm。2 s正弦往返，操作杆角从15.75°到80.950190592°再返回。此驱动用于规定运动，无实际电机选型结论。

## 参数筛选

离线筛出2144个可行参数及行程窗口，按固定加权指标排序后精细计算前三项。评分兼顾摇杆夹角、输出压角、距底部1 mm的传力比和距目标30 mm行程的偏差。权重是本次设计选择，不代表用户给出了完整工况或证明全局最优；无原图尺寸基线，不能宣称比原机提升了百分之多少。

| 排名 | QE/mm | PQ/mm | 滑道X/mm | 行程/mm | 距底部1mm理想传力比 |
|---|---:|---:|---:|---:|---:|
{rows}

选择第一项。其最小两侧摇杆夹角约35.9118°、最大输出压角28.2439°，采样归一化位置雅可比条件数最大约3.8787；这些极值来自721位置采样，未当作连续域严格极值。

## 运动和传力

原生Motion Analysis类型4、唯一操作杆Spline马达；201点/2s，冲头E与握持点H的全局Y位置/速度/加速度，以及操作杆和两侧摇杆角速度共9组曲线，与独立计算对照通过。原生CSV单位直接核验，无时间、相位或速度拟合。冲头行程{compare['native_stroke_mm']:.9f} mm。最大冲头位置/速度/加速度误差分别为{compare['native_max_errors']['ram_position_raw']:.9g} mm、{compare['native_max_errors']['ram_velocity_raw']:.9g} mm/s、{compare['native_max_errors']['ram_acceleration_raw']:.9g} mm/s²，原门槛0.05/1/20未改。

![原生与独立曲线对照](motion_comparison.png)

下死点是输出对操作杆角度导数的零点，角度80.950190592°；该姿态归一化位置雅可比行列式约−0.829659，整个约束方程未奇异。距底部1 mm时，+1 N输出阻力对应向下手力0.08381298 N，理想输出/手力比11.9313268。各刚体平衡方程与虚功独立对照；原生速度比在38个有限位置的最大相对偏差{compare['max_finite_gain_relative_error']:.9g}，门槛2%。精确死点不赋予有限冲压力额定值，也不把理论极限称作实际能力。

![有限位置的理想传力比](ideal_force_gain.png)

## 原生几何与修复

6个原生零件、12个配合，保留可编辑特征树。最终重开6件均为单实体，Body2.Check2返回0，全部特征健康。初版在起始姿态通过，但下死点发现操作杆/机架793.518823 mm³和操作杆/右摇杆6.245156 mm³两处干涉，因此全行程几何不是首轮通过。

在原机架新增HandleGripClearance（去除10500 mm³），在原右摇杆新增PinQ_Clearance（去除240 mm³）。保留原特征身份及所有铰点/杆长，不重建零件，其他4件SHA不变。修复后单实体、独立体积、特征健康和保存重开通过。首次修复在保存绑定处停止，原件哈希未变；修正绑定后成功，失败与备份均留存。

21个不同去程姿态均无BREP干涉，往返沿同一自由度分支。正对照将冲头X偏移18 mm，检出1处、14279.887223 mm³。此项为离散姿态检查，连续碰撞检测未执行。

## 动画与保存

原生SaveToAVI导出51张PNG，保留50帧组成25 fps、2 s GIF与MJPEG AVI，完成边界裁切及非静态解码检查。展示使用带边线的已验收版本；配色试验未改善辨识度，已恢复兼容的显示检查点，试验结果单独保留，未反复重算。原生Calculate昨晚共1次，本轮0次。

![原生动画](six_bar_press_native_preview.gif)

最终只读重开保持装配SHA256不变：`{final['assembly_sha256']}`。全部6件依赖SHA见FINAL_RECEIPT.json。打开native/six_bar_press.sldasm时保持同目录6件完整。

## 验证范围与可迁移记录

5项离线测试通过：181位置独立5×5笛卡尔约束导数、71位置差分、101位置15×15刚体静力平衡与虚功、死点正则性及分支/周期检查。几何算子、配合、运动曲线读取、干涉正对照和帧编码复用了既有案例流程。专用源码/测试/交付工具{len(bindings)}文件、{receipt['task_specific_physical_lines']}物理行，辅助试验生成脚本另存output，未以模型数量代替能力验收。

本例为示意图驱动的新设计，不是尺寸图盲测或既有案例换参成功率证明。读图时间、全任务总耗时和纯API耗时未测；各worker墙钟时间（含检查和关闭）见FINAL_RECEIPT.json。未使用常驻辅助代理，交接等待不适用。共享会话最后PID{final['native_pid']}，worker已结束、文档已关闭、双守卫为空、kernel锁已获取后释放；未来原生调用仍须重新检查实时状态。

单位传力忽略摩擦、重力和惯性，不是结构载荷研究。未验强度、疲劳、材料成形、轴向防脱、手部空间、制造公差、电机/飞轮或连续碰撞，不据此发布工程承载结论；未修改另一AI的材料、网格或结构研究。
'''
    (OUT/'DESIGN_REPORT.md').write_text(report, encoding='utf-8')
    with (OUT/'WORK_LOG.md').open('a', encoding='utf-8') as f:
        f.write(f"\n## 2026-10-30 最终收尾\n\n21不同姿态均0干涉，正对照1处；51原生PNG已导出，50帧/25fps/2s动画裁切及非静态检查通过。配色试验两次在显示回读门禁停止，随后回读符合但画面未改善，恢复display_before_colour兼容检查点和原带边线51帧；不将显示试验提升为几何失败，也不继续无变化试调。6件Check2=0/单实体/特征健康，最终只读重开及201×9曲线对照通过；本轮Calculate=0。最终装配SHA{final['assembly_sha256']}。报告DESIGN_REPORT.md，回执FINAL_RECEIPT.json，额度/进程保存见恢复记录。\n")
    files = {}
    def include(path, name=None):
        path = Path(path)
        files[name or path.relative_to(OUT).as_posix()] = path
    for file in (OUT/'native').iterdir():
        if file.suffix.lower() in ('.sldprt', '.sldasm'):
            include(file)
    for name in ['DESIGN_REPORT.md', 'FINAL_RECEIPT.json', 'WORK_LOG.md', 'source_receipt.json', 'source.jpeg',
                 'mechanism_labelled.png', 'ideal_force_gain.png', 'motion_comparison.png', 'analytical_cycle.png',
                 'analytical_summary.json', 'refined_comparison.json', 'screening_candidates.json',
                 'six_bar_press_native_preview.gif', 'six_bar_press_native_mjpeg.avi', 'animation_receipt.json',
                 'delivery_source_binding.json', 'offline_test_receipt.json', 'offline_tests.log', 'final_session_receipt.json']:
        include(OUT/name)
    for file in [read_path, compare_path, read_path.with_name(read_path.stem+'_comparison.csv'), frame_path, sweep_path, repair_path,
                 OUT/'build_state.json', OUT/'motion_probe_20261029_172551_state.json']:
        include(file)
    for key, value in final.items():
        if key.endswith('_csv'):
            include(value)
    include(ROOT/'examples/six_bar_press.json', 'input/six_bar_press.json')
    for name in SOURCES:
        include(ROOT/name, 'sources/'+name)
    manifest = {name: dict(bytes=file.stat().st_size, sha256=sha(file)) for name, file in sorted(files.items())}
    write(OUT/'package_manifest.json', manifest)
    include(OUT/'package_manifest.json')
    package = ROOT/'deliverables/six_bar_press_design_motion_20261030.zip'
    if package.exists():
        raise FileExistsError('Delivery already exists; preserve it: '+str(package))
    with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, file in sorted(files.items()):
            z.write(file, name)
    with zipfile.ZipFile(package) as z:
        assert z.testzip() is None
        assert all(hashlib.sha256(z.read(name)).hexdigest() == value['sha256'] for name, value in manifest.items())
    write(OUT/'delivery_receipt.json', dict(package=str(package), sha256=sha(package),
        bytes=package.stat().st_size, manifest_sha256=sha(OUT/'package_manifest.json'), entries=len(files)))
    print(json.dumps(dict(status=receipt['status'], package=str(package), sha256=sha(package),
                         native_sha256=final['assembly_sha256'], code_physical_lines=receipt['task_specific_physical_lines']), ensure_ascii=False))


if __name__ == '__main__':
    main()
