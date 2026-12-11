 
from fastapi import WebSocket
from typing import List


# Danh sách các client đang kết nối
active_connections: List[WebSocket] = []


# Tiếp nhận kết nối WebSocket
async def connect(websocket: WebSocket):
    await websocket.accept()
    active_connections.append(websocket)


# Ngắt kết nối WebSocket
def disconnect(websocket: WebSocket):
    if websocket in active_connections:
        active_connections.remove(websocket)


# Gửi dữ liệu đến một client
async def push_to_client(websocket: WebSocket, data: dict):
    await websocket.send_json(data)


# Gửi dữ liệu đến tất cả client
async def push_to_all(data: dict):
    for connection in active_connections[:]:
        try:
            await connection.send_json(data)
        except Exception:
            disconnect(connection)


# Hàm để các service khác gọi
async def push_from_sync(data: dict):
    await push_to_all(data)

