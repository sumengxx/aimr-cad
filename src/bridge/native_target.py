"""Read-only pre-mutation identity guard for one saved native part."""
from pathlib import Path
from .sw_session import cast


def require_target(app, model, *, native_pid, path, configuration):
    if type(native_pid) is not int or native_pid<=0:
        raise ValueError('EXPLICIT_NATIVE_PID_REQUIRED')
    target=Path(path)
    if not target.is_absolute() or not isinstance(configuration,str) or not configuration.strip():
        raise ValueError('ABSOLUTE_TARGET_AND_CONFIGURATION_REQUIRED')
    actual_pid=app.GetProcessID()
    if type(actual_pid) is not int or actual_pid!=native_pid:
        raise RuntimeError('TARGET_NATIVE_PID_CHANGED')
    model=cast(model,'IModelDoc2')
    if model is None:
        raise RuntimeError('TARGET_DOCUMENT_NOT_BOUND')
    name=model.GetPathName()
    if not name or Path(name).resolve()!=target.resolve():
        raise RuntimeError('TARGET_DOCUMENT_PATH_CHANGED')
    if model.GetType()!=1:
        raise RuntimeError('TARGET_PART_REQUIRED')
    active=cast(app.ActiveDoc,'IModelDoc2')
    active_name=active.GetPathName() if active is not None else ''
    if not active_name or Path(active_name).resolve()!=target.resolve():
        raise RuntimeError('TARGET_DOCUMENT_NOT_ACTIVE')
    manager=cast(model.ConfigurationManager,'IConfigurationManager')
    current=cast(manager.ActiveConfiguration,'IConfiguration')
    if current is None or current.Name!=configuration:
        raise RuntimeError('TARGET_CONFIGURATION_CHANGED')
    return dict(native_pid=native_pid,path=str(target.resolve()),configuration=configuration)
