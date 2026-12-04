"""Lazy NetCDF metadata and slice reader. No GUI dependency._AUTH:HYW"""
from __future__ import annotations
import inspect
import os
import re
import numpy as np
import xarray as xr


def open_nc(path):
    opts = dict(decode_times=False, decode_timedelta=False, mask_and_scale=True, cache=False)
    if 'create_default_indexes' in inspect.signature(xr.open_dataset).parameters:
        opts['create_default_indexes'] = False
    return xr.open_dataset(path, **opts)


def attrs_for(v):
    a = dict(v.attrs)
    for k in ('_FillValue', 'missing_value', 'scale_factor', 'add_offset', 'dtype', 'chunksizes', 'zlib', 'complevel'):
        if k in v.encoding and v.encoding[k] is not None:
            a.setdefault(k, v.encoding[k])
    return a


def role(name, attrs):
    n = name.lower(); std = str(attrs.get('standard_name', '')).lower()
    units = str(attrs.get('units', '')).lower().replace(' ', '_')
    axis = str(attrs.get('axis', '')).upper()
    if std == 'longitude' or units in ('degrees_east','degree_east','degrees_e','degree_e','degreese','degreee') or re.fullmatch(r'(lon|longitude|nav_lon|xlon|xlong|glon|lonc|longitudes)([_].*)?', n):
        return 'lon'
    if std == 'latitude' or units in ('degrees_north','degree_north','degrees_n','degree_n','degreesn','degreen') or re.fullmatch(r'(lat|latitude|nav_lat|xlat|glat|latc|latitudes)([_].*)?', n):
        return 'lat'
    if std == 'time' or axis == 'T' or ' since ' in units.replace('_',' ') or n in ('time','times','valid_time','ocean_time','itime'):
        return 'time'
    if axis == 'Z' or attrs.get('positive') in ('up','down') or n in ('depth','deptht','lev','level','z','siglay','siglev','plev','pressure','altitude','height'):
        return 'depth'
    if axis == 'X' or std == 'projection_x_coordinate': return 'x'
    if axis == 'Y' or std == 'projection_y_coordinate': return 'y'
    return ''


def metadata(path):
    with open_nc(path) as ds:
        variables = {}
        for name,v in ds.variables.items():
            a = attrs_for(v)
            variables[name] = dict(dims=tuple(v.dims), shape=tuple(v.shape), dtype=str(v.encoding.get('dtype',v.dtype)), decoded_dtype=str(v.dtype), attrs=a,
                                   units=str(v.attrs.get('units','')), long_name=str(v.attrs.get('long_name',v.attrs.get('standard_name',''))), role=role(name,v.attrs), numeric=np.dtype(v.dtype).kind in 'iufb', coord=name in ds.coords)
        with open(path,'rb') as f: magic=f.read(8)
        fmt = {'\x01':'NetCDF-3 classic','\x02':'NetCDF-3 64-bit offset','\x05':'NetCDF-3 CDF5'}.get(chr(magic[3]),'NetCDF-3') if magic.startswith(b'CDF') else ('HDF5 / NetCDF-4' if magic.startswith(b'\x89HDF') else '未知')
        return dict(path=path, size=os.path.getsize(path), format=fmt, dims=dict(ds.sizes), attrs=dict(ds.attrs), variables=variables)


def dim_role(meta,d):
    return meta['variables'].get(d,{}).get('role') or role(d,{})


def axes_for(meta, name):
    """Return candidates and default X/Y keys. @dim denotes a synthetic index."""
    m=meta['variables'][name]; dims=m['dims']; dimset=set(dims)
    candidates={}
    for k,v in meta['variables'].items():
        vd=v['dims']
        if k == name or not v['numeric'] or not vd or len(vd)>2 or not set(vd)<=dimset: continue
        if v['role'] in ('lon','lat','x','y') or (len(vd)==1 and (v['coord'] or k==vd[0])):
            candidates[k]=dict(dims=vd, role=v['role'], label=f'{k} ({", ".join(vd)})')
    for d in dims:
        candidates['@'+d]=dict(dims=(d,),role=dim_role(meta,d),label=f'{d} [索引]')
    def find(r):
        return [k for k,v in candidates.items() if v['role']==r and not k.startswith('@')]
    for rx,ry in [('lon','lat'),('x','y')]:
        for x in find(rx):
            for y in find(ry):
                try: spatial_dims(candidates,x,y,dims); return candidates,x,y
                except ValueError: pass
    if len(dims)>=2:
        spatial=[d for d in dims if dim_role(meta,d) not in ('time','depth')]
        dd=spatial if len(spatial)>=2 else list(dims)
        def key(d): return d if d in candidates and candidates[d]['dims']==(d,) else '@'+d
        return candidates,key(dd[-1]),key(dd[-2])
    return candidates,None,None


def spatial_dims(candidates,x,y,dims):
    if not x or not y or x==y: raise ValueError('请选择不同的 X、Y 坐标。')
    a,b=candidates[x]['dims'],candidates[y]['dims']
    if len(a)==len(b)==1:
        return (b[0],a[0]) if a!=b else a
    union=set(a)|set(b)
    if len(union)!=2 or (len(a)==2 and len(b)==2 and set(a)!=set(b)):
        raise ValueError('X、Y 坐标必须共享兼容的空间维度。')
    return tuple(d for d in dims if d in union)


def display_coord(ds,d,i):
    if d not in ds.variables or ds[d].dims!=(d,): return str(i)
    v=ds[d]; val=np.asarray(v.isel({d:i}).values).item(); units=v.attrs.get('units','')
    if role(d,v.attrs)=='time' and ' since ' in str(units):
        try:
            from xarray.coding.times import decode_cf_datetime
            t=decode_cf_datetime(np.array([val]),units,v.attrs.get('calendar','standard'))[0]
            return str(t).replace('T',' ').split('.')[0]
        except Exception: pass
    return f'{val:.8g} {units}'.strip() if isinstance(val,(int,float,np.number)) else str(val)


def load_slice(path,name,x,y,indices,max_axis=800,max_points=180000):
    """Read only the selected slice; stride before loading into memory."""
    with open_nc(path) as ds:
        v=ds[name]; dims=tuple(v.dims)
        if v.dtype.kind not in 'iufb': raise ValueError('非数值变量仅支持查看元数据。')
        if any(s==0 for s in v.shape): raise ValueError('变量包含长度为 0 的维度。')
        def axis_dims(k): return (k[1:],) if k.startswith('@') else tuple(ds[k].dims)
        if x and y:
            cc={k:{'dims':axis_dims(k)} for k in (x,y)}
            sd=spatial_dims(cc,x,y,dims)
        else:
            sd=dims[-1:] if dims else ()
        idx={d:max(0,min(ds.sizes[d]-1,int(indices.get(d,0)))) for d in dims if d not in sd}
        steps={d:max(1,int(np.ceil(ds.sizes[d]/(max_points if len(sd)==1 and x and y else max_axis)))) for d in sd}
        sel={**idx,**{d:slice(None,None,steps[d]) for d in sd}}
        vv=v.isel(sel)
        if sd: vv=vv.transpose(*sd)
        data=np.array(vv.values,dtype=float,copy=True)
        data[~np.isfinite(data)]=np.nan
        # Honor CF valid range only when not packed (packed valid bounds refer to stored values).
        if 'scale_factor' not in v.encoding and 'add_offset' not in v.encoding:
            valid=v.attrs.get('valid_range')
            lo=v.attrs.get('valid_min', None); hi=v.attrs.get('valid_max',None)
            if valid is not None and np.size(valid)==2: lo,hi=np.ravel(valid)
            if lo is not None: data[data<float(lo)]=np.nan
            if hi is not None: data[data>float(hi)]=np.nan
        def get_axis(k):
            if k.startswith('@'):
                d=k[1:]; return np.arange(0,ds.sizes[d],steps[d]),(d,),d+' index'
            c=ds[k]; sub=c.isel({d:sel[d] for d in c.dims}); order=tuple(d for d in sd if d in sub.dims)
            if order: sub=sub.transpose(*order)
            return np.asarray(sub.values,dtype=float),tuple(sub.dims),k
        kind='scalar'; xx=yy=None; xl=yl=''
        if x and y:
            xx,xd,xl=get_axis(x); yy,yd,yl=get_axis(y)
            if len(sd)==1: kind='points'
            elif xx.ndim==yy.ndim==1 and xd!=yd: kind='grid'
            else:
                kind='mesh'
                def expand(a,ad):
                    if a.ndim==2: return a
                    return np.broadcast_to(a.reshape(tuple(len(a) if d==ad[0] else 1 for d in sd)),data.shape)
                xx,yy=expand(xx,xd),expand(yy,yd)
        elif sd:
            d=sd[0]; k=d if d in ds.variables and ds[d].dims==(d,) and ds[d].dtype.kind in 'iufb' else '@'+d
            xx,_,xl=get_axis(k); kind='line'
        return dict(kind=kind,x=xx,y=yy,data=data,xlabel=xl,ylabel=yl,units=str(v.attrs.get('units','')),name=name,long_name=str(v.attrs.get('long_name','')),indices=idx,labels={d:display_coord(ds,d,i) for d,i in idx.items()},steps=steps,shape=tuple(v.shape),sample_shape=data.shape)
