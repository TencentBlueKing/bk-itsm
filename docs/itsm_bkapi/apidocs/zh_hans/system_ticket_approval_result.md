### 功能描述

审批结果查询，支持根据单号批量查询单据的审批结果及基本信息。

### 请求方法与路径

POST `/system/v2/itsm/system_ticket_approval_result/`

### 请求参数

{{ common_args_desc }}

本接口仅需应用认证及接口调用权限，无需用户登录凭证。

#### 接口参数

| 字段        | 类型     | 必选  | 描述                         |
| --------- | ------ | --- | -------------------------- |
| sn        | list | 是   | 单号                       |



### 请求参数示例

```json
{  
    "bk_app_secret": "xxxx", 
    "bk_app_code": "xxxx", 
    "sn": ["NO2019090XXXXXXXX"]
}  
```

### 返回结果示例

```json
{
    "result": true,
    "code": 0,
    "message": "success",
    "data": [{
        "sn": "REQ20200831000005",
        "title": "测试内置审批",
        "ticket_url": "https://***",
        "current_status": "FINISHED",
        "updated_by": "xx,xxx",
        "update_at": "2020-08-31 20:57:22",
        "approve_result": true
    }]
}
```

### 返回结果参数说明

| 字段      | 类型        | 描述                      |
| ------- | --------- | ----------------------- |
| result  | bool      | 返回结果，true为成功，false为失败   |
| code    | int       | 返回码，0表示成功，其他值表示失败       |
| message | string    | 错误信息                    |
| data    | list    | 返回数据 |

### data

| 字段                     | 类型     | 描述       |
| ---------------------- | ------ | -------- |
| sn                     | string | 单号     |
| title                  | string | 单据标题     |
| current_status         | string | 单据当前状态，RUNNING（处理中）/FINISHED（已结束）/TERMINATED（被终止）   |
| ticket_url             | string | 单据地址   |
| updated_by             | string | 最近更新者    |
| update_at              | string | 最近更新时间   |
| approve_result         | boolean| 审批结果，True 为通过，False 为未通过或流程尚未结束 |
