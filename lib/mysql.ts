import mysql, { type Pool, type PoolConnection, type RowDataPacket } from "mysql2/promise";

const globalDatabase = globalThis as typeof globalThis & { starMysqlPool?: Pool };

function required(name: string) {
  const value = process.env[name]?.trim();
  if (!value) throw new Error(`缺少数据库环境变量 ${name}，请检查 .env.local`);
  return value;
}

function databasePool() {
  if (globalDatabase.starMysqlPool) return globalDatabase.starMysqlPool;
  const pool = mysql.createPool({
    host: required("MYSQL_HOST"),
    port: Number(required("MYSQL_PORT")),
    user: required("MYSQL_USER"),
    password: required("MYSQL_PASSWORD"),
    database: required("MYSQL_DATABASE"),
    charset: "utf8mb4",
    timezone: "+08:00",
    dateStrings: true,
    supportBigNumbers: true,
    bigNumberStrings: true,
    connectionLimit: 8,
    connectTimeout: 10000,
    queueLimit: 32,
    enableKeepAlive: true,
  });
  globalDatabase.starMysqlPool = pool;
  return pool;
}

export async function queryRows<T extends RowDataPacket>(sql: string, params: Array<string | number | null | boolean | Date> = []) {
  const connection = await databasePool().getConnection();
  try {
    // 大区间聚合可能需要数分钟；给数据库和驱动留出一致的三分钟上限。
    await connection.query("SET SESSION max_execution_time=180000");
    const [rows] = await connection.execute<T[]>({ sql, timeout: 185000 }, params);
    return rows;
  } catch (error) {
    if ((error as { code?: string }).code === "PROTOCOL_SEQUENCE_TIMEOUT") connection.destroy();
    throw error;
  } finally {
    connection.release();
  }
}

export async function withTransaction<T>(action: (connection: PoolConnection) => Promise<T>): Promise<T> {
  const connection = await databasePool().getConnection();
  try {
    await connection.beginTransaction();
    const result = await action(connection);
    await connection.commit();
    return result;
  } catch (error) {
    await connection.rollback();
    throw error;
  } finally {
    connection.release();
  }
}
