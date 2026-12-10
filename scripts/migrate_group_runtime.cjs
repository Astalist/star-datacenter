const fs=require('node:fs');
const mysql=require('mysql2/promise');
require('@next/env').loadEnvConfig(process.cwd(),true);
(async()=>{
 const c=await mysql.createConnection({host:process.env.MYSQL_HOST,port:Number(process.env.MYSQL_PORT),user:process.env.MYSQL_USER,password:process.env.MYSQL_PASSWORD,database:process.env.MYSQL_DATABASE});
 try {
  const columns={account_upload_group:{profile_root:"VARCHAR(1024) NOT NULL DEFAULT ''",desired_running:'BOOLEAN NOT NULL DEFAULT FALSE',run_state:"VARCHAR(24) NOT NULL DEFAULT 'stopped'",run_message:"VARCHAR(500) NOT NULL DEFAULT ''",run_id:"VARCHAR(64) NOT NULL DEFAULT ''",run_pid:'INT NULL',run_heartbeat:'DATETIME(3) NULL'},account_login_binding:{profile_path:"VARCHAR(1024) NOT NULL DEFAULT ''",desired_profile_root:"VARCHAR(1024) NOT NULL DEFAULT ''",profile_action:"VARCHAR(16) NOT NULL DEFAULT 'none'",profile_revision:'BIGINT NOT NULL DEFAULT 0',profile_error:"VARCHAR(500) NOT NULL DEFAULT ''"}};
  for(const [table,defs] of Object.entries(columns))for(const [name,def] of Object.entries(defs)){
   const [found]=await c.execute('SELECT 1 FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name=? AND column_name=?',[table,name]);
   if(!found.length)await c.query('ALTER TABLE '+table+' ADD COLUMN '+name+' '+def);
  }
  const [settings]=await c.query("SELECT value_json FROM app_settings WHERE namespace='runtime'");
  const saved=settings[0]?(typeof settings[0].value_json==='string'?JSON.parse(settings[0].value_json):settings[0].value_json):{};
  await c.execute("UPDATE account_upload_group SET profile_root=? WHERE id=1 AND profile_root=''",[saved.loginProfileRoot||'D:/file/profiles']);
  await c.execute("UPDATE account_group_assignment SET upload_group_id=1 WHERE upload_group_id=2");
  await c.execute("UPDATE account_info SET account_group=1 WHERE account_group=2");
  await c.execute("UPDATE account_upload_group SET deleted=1 WHERE id=2 AND system_type='offline'");
  const config=JSON.parse(fs.readFileSync('services/scan/config.json','utf8').replace(/^\uFEFF/,''));
  const accounts=JSON.parse(fs.readFileSync(config.accounts_file,'utf8').replace(/^\uFEFF/,''));
  for(const row of accounts)await c.execute("UPDATE account_login_binding SET profile_path=? WHERE expected_user_id=? AND profile_path=''",[row.user_data_dir,String(row.user_id)]);
  console.log('Group directories, process state and per-account profile migration columns ready.');
 }finally{await c.end();}
})().catch(e=>{console.error(e.message);process.exitCode=1;});
