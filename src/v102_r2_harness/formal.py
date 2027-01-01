from environment import W
import contextlib
def template(rows):
    if rows==1048576:
        from panel import T4
        return T4
    assert rows in (4194304,8388608)
    path=W/f'template_{rows}.sqlite'
    if not path.exists():
        import sqlite3
        private=path.with_suffix('.new')
        assert not private.exists()
        db=sqlite3.connect(private)
        db.execute('pragma page_size=4096')
        db.execute('create table kv(id integer primary key,version integer not null,payload blob not null)')
        for i in range(0,rows,16384):
            db.execute('with recursive a(i) as (values(?) union all select i+1 from a where i<?) insert into kv select i,0,zeroblob(3960) from a',(i,i+16383))
        db.commit()
        assert db.execute('pragma integrity_check').fetchall()==[('ok',)]
        assert db.execute('select count(*) from kv').fetchone()==(rows,)
        db.close()
        private.rename(path)
    return path
@contextlib.contextmanager
def setup(db,env,out,c):
    assert c['media']=='single'
    yield
