"""Parts-only BOM/balloon identity coverage. This does not approve manufacture."""
from collections import Counter
from pathlib import Path
import re


def plain_table_text(text):
    return re.sub(r'<[^>]*>', '', text).strip()


def drawing_instance_name(component, source_components, root_model, view_model, source_config, view_config):
    name = component['instance']
    if (Path(root_model).resolve() != Path(view_model).resolve()
            or not source_config or source_config != view_config):
        return name
    # Drawing contexts add a virtual root occurrence (e.g. fixture-1), which
    # differs from RootDrawingComponent.Name2 (fixture). Prove the source
    # occurrence using its full suffix and file in the same assembly configuration.
    # View-context components can return an empty ReferencedConfiguration. In
    # that case only a unique occurrence from the configured source may resolve it.
    names = {name, name.split('/', 1)[1]} if '/' in name else {name}
    matches = [r['instance'] for r in source_components
               if r['instance'] in names and model_key(r)[0] == model_key(component)[0]
               and (not component['configuration'] or r['configuration'] == component['configuration'])]
    return matches[0] if len(matches) == 1 else name


def model_key(row):
    return (str(Path(row['model']).resolve()).casefold(), row['configuration'])


def evaluate(contract, observation):
    if (contract.get('version') != 1 or contract.get('mode') != 'parts_only'
            or not contract.get('components') or not isinstance(contract.get('pending_items'), list)):
        raise ValueError('EXPLICIT_PARTS_ONLY_ASSEMBLY_COVERAGE_REQUIRED')
    expected = {r['instance']: r for r in contract['components']}
    if len(expected) != len(contract['components']) or any(not r['instance'] or '/' in r['instance'] or not r['configuration'] for r in expected.values()):
        raise ValueError('UNIQUE_CONFIGURED_COMPONENT_INSTANCES_REQUIRED')
    issues = []
    actual = observation['components']
    if (str(Path(observation['assembly']).resolve()).casefold() != str(Path(contract['assembly']).resolve()).casefold()
            or observation['configuration'] != contract['configuration']):
        issues.append('ASSEMBLY_MODEL_OR_CONFIGURATION_MISMATCH')
    if Counter(r['instance'] for r in actual) != Counter(expected.keys()):
        issues.append('ASSEMBLY_INSTANCE_SET_MISMATCH')
    for row in actual:
        if row['instance'] in expected and model_key(row) != model_key(expected[row['instance']]):
            issues.append('ASSEMBLY_COMPONENT_MODEL_OR_CONFIGURATION_MISMATCH')
    views = {r['name']: r for r in observation['views']}
    tables = observation['tables']
    if len(tables) != 1:
        issues.append('ONE_PARTS_ONLY_BOM_REQUIRED')
    members = []; keys = []; covered_items = set(); rows_by_item = {}
    for table in tables:
        if table['type'] != 1:
            issues.append('BOM_LEVEL_MISMATCH')
        for row in table['rows']:
            number = row['item']; names = row['components']; members.extend(names)
            if not number or number in rows_by_item:
                issues.append('DUPLICATE_OR_MISSING_BOM_ITEM_NUMBER')
            rows_by_item[number] = (table['name'], row)
            if row['quantity'] != len(names) or row['native_count'] != len(names):
                issues.append('BOM_QUANTITY_MISMATCH')
            row_keys = {model_key(expected[n]) for n in names if n in expected}
            if len(row_keys) != 1 or len(names) != len(set(names)) or any(n not in expected for n in names):
                issues.append('BOM_COMPONENT_MODEL_GROUP_MISMATCH')
            keys.extend(row_keys)
    if Counter(members) != Counter(expected.keys()):
        issues.append('BOM_INSTANCE_COVERAGE_MISMATCH')
    if len(keys) != len(set(keys)):
        issues.append('SPLIT_DUPLICATE_PARTS_ONLY_ROW')
    for balloon in observation['balloons']:
        number = balloon['item']; view = views.get(balloon['view'])
        if balloon.get('item_text_style') != 2:  # swDetailingNoteTextItemNumber, not the auto-balloon options enum.
            issues.append('BALLOON_NOT_LINKED_ITEM_NUMBER')
        if number not in rows_by_item:
            issues.append('UNKNOWN_BALLOON_ITEM'); continue
        table, row = rows_by_item[number]
        if view is None or view['model'].casefold() != str(Path(contract['assembly']).resolve()).casefold():
            issues.append('BALLOON_VIEW_MODEL_MISMATCH'); continue
        if view['configuration'] != contract['configuration'] or view['linked_bom'] != table:
            issues.append('BALLOON_VIEW_CONFIGURATION_OR_BOM_LINK_MISMATCH')
        attached = balloon['components']
        if not attached or any(n not in row['components'] for n in attached):
            issues.append('BALLOON_COMPONENT_ATTACHMENT_MISMATCH')
        if any(n not in view['visible_components'] for n in attached):
            issues.append('BALLOON_COMPONENT_NOT_VISIBLE')
        if balloon['dangling'] is not False or balloon['is_bom'] is not True:
            issues.append('BALLOON_DANGLING_OR_NOT_NATIVE_BOM')
        if attached:
            covered_items.add(number)
    missing = sorted(set(rows_by_item)-covered_items)
    if missing:
        issues.append('BOM_ITEM_WITHOUT_BALLOON')
    return dict(ok=not issues, issues=sorted(set(issues)), missing_item_numbers=missing,
                pending_items=list(contract['pending_items']), engineering_accepted=False,
                manufacturing_accepted=False, scope='Declared flat parts-only instances, native quantities, views and balloon attachments')


def observe(session, assembly_model):
    """Caller owns the native lock. Facts are collected independently of the contract."""
    from bridge.sw_session import cast
    source_config = str(cast(cast(assembly_model.ConfigurationManager,'IConfigurationManager').ActiveConfiguration,'IConfiguration').Name)
    components = [cast(c, 'IComponent2') for c in (cast(assembly_model, 'IAssemblyDoc').GetComponents(False) or ())]
    actual = [dict(instance=str(c.Name2), model=str(Path(c.GetPathName()).resolve()),
                   configuration=str(c.ReferencedConfiguration)) for c in components]
    views = []; tables = {}; balloons = []
    for view in session.views():
        name = str(view.GetName2())
        if view.Type != 1:
            root = cast(cast(view.RootDrawingComponent,'IDrawingComponent').Component,'IComponent2')
            root_name, root_model = str(root.Name2), str(root.GetPathName())
            visible_entities = [cast(c,'IComponent2') for c in (view.GetVisibleComponents() or ())]
            visible_raw = [dict(instance=str(c.Name2),model=str(c.GetPathName()),configuration=str(c.ReferencedConfiguration)) for c in visible_entities]
            visible = [drawing_instance_name(c,actual,root_model,view.GetReferencedModelName(),source_config,str(view.ReferencedConfiguration)) for c in visible_raw]
            views.append(dict(name=name, model=str(Path(view.GetReferencedModelName()).resolve()),
                configuration=str(view.ReferencedConfiguration), visible_components=visible,
                visible_component_names_raw=visible_raw, drawing_root=dict(name=root_name,model=root_model),
                linked_bom=str(view.GetKeepLinkedToBOMName()) if view.GetKeepLinkedToBOM() else None))
        for raw in view.GetTableAnnotations() or ():
            table = cast(raw, 'ITableAnnotation')
            if table.Type != 2:
                continue
            bom = cast(raw, 'IBomTableAnnotation'); feature = cast(bom.BomFeature, 'IBomFeature')
            fid = str(cast(feature.GetFeature(), 'IFeature').Name)
            if fid in tables:
                continue
            titles = [str(table.GetColumnTitle(i)) for i in range(table.ColumnCount)]
            quantity = next((i for i,t in enumerate(titles) if plain_table_text(t).rstrip('.').upper() in ('数量','QTY','QUANTITY')), None)
            rows = []
            for index in range(table.RowCount):
                raw_count = bom.GetComponentsCount2(index, '')
                if not isinstance(raw_count, (tuple,list)) or len(raw_count) != 3:
                    raise RuntimeError('BOM_COMPONENT_COUNT_OUTPUT_UNVERIFIED')
                count, item, part = raw_count
                if count == 0:
                    continue
                names = [str(cast(c,'IComponent2').Name2) for c in (bom.GetComponents2(index, '') or ())]
                text = plain_table_text(str(table.DisplayedText2(index, quantity, False))) if quantity is not None else ''
                rows.append(dict(item=str(item), part_number=str(part), components=names, native_count=count,
                                 quantity=int(text) if text.isdecimal() else None, quantity_text=text))
            tables[fid] = dict(name=fid, type=int(feature.TableType), column_titles=titles, rows=rows)
        if view.Type == 1:
            continue
        for raw in view.GetNotes() or ():
            note = cast(raw, 'INote')
            if not note.IsBomBalloon():
                continue
            annotation = cast(note.GetAnnotation(), 'IAnnotation')
            entities = list(annotation.GetAttachedEntities3() or ())
            types = list(annotation.GetAttachedEntityTypes() or ())
            attached = []
            for kind, entity in zip(types, entities):
                component = cast(entity, 'IComponent2') if kind == 20 else cast(cast(entity,'IEntity').GetComponent(),'IComponent2')
                if component is not None:
                    attached.append(str(component.Name2))
            balloons.append(dict(name=str(annotation.GetName()), view=name, item=str(note.GetBomBalloonText(True)),
                components=sorted(set(attached)), attachment_types=types, dangling=annotation.IsDangling(), is_bom=True,
                item_text_style=note.GetBomBalloonTextStyle(True)))
    return dict(assembly=str(Path(assembly_model.GetPathName()).resolve()),configuration=source_config,
                components=actual, views=views, tables=list(tables.values()), balloons=balloons)
