#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include "eos_sdk.h"
#include "eos_logging.h"
#include "eos_connect.h"
#include "eos_p2p.h"

#define MAX_CHUNK_PAYLOAD 1140

static EOS_HPlatform      g_platform   = NULL;
static EOS_HConnect       g_connect    = NULL;
static EOS_HP2P           g_p2p        = NULL;
static EOS_ProductUserId  g_local_puid = NULL;
static char               g_puid_str[EOS_PRODUCTUSERID_MAX_LENGTH + 1] = {0};

static void EOS_CALL on_eos_log(const EOS_LogMessage* msg) {
    if (msg->Level <= EOS_LOG_Info) {
        printf("[EOS-SDK][%s] %s\n", msg->Category, msg->Message);
    }
}

static void EOS_CALL on_incoming_connection(const EOS_P2P_OnIncomingConnectionRequestInfo* data) {
    char remote_str[EOS_PRODUCTUSERID_MAX_LENGTH + 1] = {0};
    int32_t len = sizeof(remote_str);
    EOS_ProductUserId_ToString(data->RemoteUserId, remote_str, &len);
    printf("[EOS] Accepting P2P connection from: %s (socket=%s)\n", remote_str, data->SocketId->SocketName);

    EOS_P2P_AcceptConnectionOptions opts = {0};
    opts.ApiVersion   = EOS_P2P_ACCEPTCONNECTION_API_LATEST;
    opts.LocalUserId  = g_local_puid;
    opts.RemoteUserId = data->RemoteUserId;
    opts.SocketId     = data->SocketId;
    EOS_EResult res = EOS_P2P_AcceptConnection(g_p2p, &opts);
    printf("[EOS] AcceptConnection result: %s\n", EOS_EResult_ToString(res));
}

static void EOS_CALL on_connection_established(const EOS_P2P_OnPeerConnectionEstablishedInfo* data) {
    printf("[EOS] P2P Connection ESTABLISHED! (NetworkType=%d, ConnectionType=%d)\n",
           (int)data->NetworkType, (int)data->ConnectionType);
}

static void EOS_CALL on_connection_closed(const EOS_P2P_OnRemoteConnectionClosedInfo* data) {
    printf("[EOS] P2P Connection CLOSED (reason=%d)\n", (int)data->Reason);
}

static void register_p2p_listeners(void) {
    EOS_P2P_SocketId socket_id = {0};
    socket_id.ApiVersion = EOS_P2P_SOCKETID_API_LATEST;
    strncpy(socket_id.SocketName, "vypersync", sizeof(socket_id.SocketName) - 1);

    EOS_P2P_AddNotifyPeerConnectionRequestOptions req_opts = {0};
    req_opts.ApiVersion  = EOS_P2P_ADDNOTIFYPEERCONNECTIONREQUEST_API_LATEST;
    req_opts.LocalUserId = g_local_puid;
    req_opts.SocketId    = &socket_id;
    EOS_NotificationId req_id = EOS_P2P_AddNotifyPeerConnectionRequest(g_p2p, &req_opts, NULL, on_incoming_connection);

    EOS_P2P_AddNotifyPeerConnectionEstablishedOptions est_opts = {0};
    est_opts.ApiVersion  = EOS_P2P_ADDNOTIFYPEERCONNECTIONESTABLISHED_API_LATEST;
    est_opts.LocalUserId = g_local_puid;
    est_opts.SocketId    = &socket_id;
    EOS_P2P_AddNotifyPeerConnectionEstablished(g_p2p, &est_opts, NULL, on_connection_established);

    EOS_P2P_AddNotifyPeerConnectionClosedOptions close_opts = {0};
    close_opts.ApiVersion  = EOS_P2P_ADDNOTIFYPEERCONNECTIONCLOSED_API_LATEST;
    close_opts.LocalUserId = g_local_puid;
    close_opts.SocketId    = &socket_id;
    EOS_P2P_AddNotifyPeerConnectionClosed(g_p2p, &close_opts, NULL, on_connection_closed);

    printf("[EOS] P2P listeners registered (req_notif_id=%llu)\n", (unsigned long long)req_id);
}

static void EOS_CALL on_connect_login(const EOS_Connect_LoginCallbackInfo* data) {
    if (data->ResultCode == EOS_Success) {
        g_local_puid = data->LocalUserId;
        int32_t len = sizeof(g_puid_str);
        EOS_ProductUserId_ToString(g_local_puid, g_puid_str, &len);
        register_p2p_listeners();
        printf("[EOS] Ready! Local PUID: %s\n", g_puid_str);
    } else {
        printf("[EOS] Login failed: %s\n", EOS_EResult_ToString(data->ResultCode));
    }
}

static void login_with_device_id(void) {
    EOS_Connect_Credentials creds = {0};
    creds.ApiVersion = EOS_CONNECT_CREDENTIALS_API_LATEST;
    creds.Type       = EOS_ECT_DEVICEID_ACCESS_TOKEN;

    EOS_Connect_UserLoginInfo user_info = {0};
    user_info.ApiVersion  = EOS_CONNECT_USERLOGININFO_API_LATEST;
    user_info.DisplayName = "VyperPlayer";

    EOS_Connect_LoginOptions opts = {0};
    opts.ApiVersion    = EOS_CONNECT_LOGIN_API_LATEST;
    opts.Credentials   = &creds;
    opts.UserLoginInfo = &user_info;

    EOS_Connect_Login(g_connect, &opts, NULL, on_connect_login);
}

static void EOS_CALL on_create_device_id(const EOS_Connect_CreateDeviceIdCallbackInfo* data) {
    if (data->ResultCode == EOS_Success || data->ResultCode == EOS_DuplicateNotAllowed) {
        login_with_device_id();
    } else {
        printf("[EOS] Device ID error: %s\n", EOS_EResult_ToString(data->ResultCode));
    }
}

int eos_init(const char* product_id, const char* sandbox_id,
             const char* deployment_id, const char* client_id,
             const char* client_secret) {
    EOS_InitializeOptions init_opts = {0};
    init_opts.ApiVersion     = EOS_INITIALIZE_API_LATEST;
    init_opts.ProductName    = "VyperDrive";
    init_opts.ProductVersion = "0.1.0";

    if (EOS_Initialize(&init_opts) != EOS_Success) return -1;

    EOS_Logging_SetCallback(on_eos_log);
    EOS_Logging_SetLogLevel(EOS_LC_P2P, EOS_LOG_VeryVerbose);
    EOS_Logging_SetLogLevel(EOS_LC_Connect, EOS_LOG_Warning);

    EOS_Platform_Options plat_opts = {0};
    plat_opts.ApiVersion   = EOS_PLATFORM_OPTIONS_API_LATEST;
    plat_opts.ProductId    = product_id;
    plat_opts.SandboxId    = sandbox_id;
    plat_opts.DeploymentId = deployment_id;
    plat_opts.ClientCredentials.ClientId     = client_id;
    plat_opts.ClientCredentials.ClientSecret = client_secret;
    plat_opts.Flags = EOS_PF_DISABLE_OVERLAY | EOS_PF_DISABLE_SOCIAL_OVERLAY;

    g_platform = EOS_Platform_Create(&plat_opts);
    if (!g_platform) return -2;

    g_connect = EOS_Platform_GetConnectInterface(g_platform);
    g_p2p     = EOS_Platform_GetP2PInterface(g_platform);

    EOS_P2P_SetRelayControlOptions relay_opts = {0};
    relay_opts.ApiVersion   = EOS_P2P_SETRELAYCONTROL_API_LATEST;
    relay_opts.RelayControl = EOS_RC_AllowRelays;
    EOS_P2P_SetRelayControl(g_p2p, &relay_opts);

    EOS_Connect_CreateDeviceIdOptions dev_opts = {0};
    dev_opts.ApiVersion  = EOS_CONNECT_CREATEDEVICEID_API_LATEST;
    dev_opts.DeviceModel = "PC";
    EOS_Connect_CreateDeviceId(g_connect, &dev_opts, NULL, on_create_device_id);

    return 0;
}

void eos_tick(void) {
    if (g_platform) EOS_Platform_Tick(g_platform);
}

uint64_t eos_get_outgoing_queue_bytes(void) {
    if (!g_p2p) return 0;
    EOS_P2P_GetPacketQueueInfoOptions opts = {0};
    opts.ApiVersion = EOS_P2P_GETPACKETQUEUEINFO_API_LATEST;
    EOS_P2P_PacketQueueInfo info = {0};
    if (EOS_P2P_GetPacketQueueInfo(g_p2p, &opts, &info) == EOS_Success) {
        return info.OutgoingPacketQueueCurrentSizeBytes;
    }
    return 0;
}


void eos_set_force_relays(int force) {
    if (!g_p2p) return;
    EOS_P2P_SetRelayControlOptions relay_opts = {0};
    relay_opts.ApiVersion   = EOS_P2P_SETRELAYCONTROL_API_LATEST;
    relay_opts.RelayControl = force ? EOS_RC_ForceRelays : EOS_RC_AllowRelays;
    EOS_P2P_SetRelayControl(g_p2p, &relay_opts);
    printf("[EOS] Relay mode set to: %s\n", force ? "FORCE_RELAYS" : "ALLOW_RELAYS");
}

const char* eos_get_local_puid(void) {
    return g_puid_str;
}

int eos_send_raw(const char* remote_puid_str, const void* data, uint32_t size, int reliable) {
    if (!g_local_puid || size > 1170) return -1;

    EOS_ProductUserId remote_puid = EOS_ProductUserId_FromString(remote_puid_str);
    EOS_P2P_SocketId socket_id = {0};
    socket_id.ApiVersion = EOS_P2P_SOCKETID_API_LATEST;
    strncpy(socket_id.SocketName, "vypersync", sizeof(socket_id.SocketName) - 1);

    EOS_P2P_SendPacketOptions opts = {0};
    opts.ApiVersion            = EOS_P2P_SENDPACKET_API_LATEST;
    opts.LocalUserId           = g_local_puid;
    opts.RemoteUserId          = remote_puid;
    opts.SocketId              = &socket_id;
    opts.Channel               = 0;
    opts.DataLengthBytes       = size;
    opts.Data                  = data;
    opts.bAllowDelayedDelivery = EOS_TRUE;
    opts.Reliability           = reliable ? EOS_PR_ReliableOrdered : EOS_PR_UnreliableUnordered;

    return (int)EOS_P2P_SendPacket(g_p2p, &opts);
}

int eos_send_fragmented(const char* remote_puid_str, uint32_t msg_seq,
                        const uint8_t* data, uint32_t size) {
    if (!g_local_puid || size == 0) return -1;

    uint32_t total_chunks = (size + MAX_CHUNK_PAYLOAD - 1) / MAX_CHUNK_PAYLOAD;
    if (total_chunks > 255) return -2;

    EOS_ProductUserId remote_puid = EOS_ProductUserId_FromString(remote_puid_str);
    EOS_P2P_SocketId socket_id = {0};
    socket_id.ApiVersion = EOS_P2P_SOCKETID_API_LATEST;
    strncpy(socket_id.SocketName, "vypersync", sizeof(socket_id.SocketName) - 1);

    uint8_t pkt_buf[1160];
    pkt_buf[0] = 0xFE;
    memcpy(&pkt_buf[1], &msg_seq, 4);
    pkt_buf[6] = (uint8_t)total_chunks;

    EOS_P2P_SendPacketOptions opts = {0};
    opts.ApiVersion            = EOS_P2P_SENDPACKET_API_LATEST;
    opts.LocalUserId           = g_local_puid;
    opts.RemoteUserId          = remote_puid;
    opts.SocketId              = &socket_id;
    opts.Channel               = 1;
    opts.bAllowDelayedDelivery = EOS_FALSE;
    opts.Reliability           = EOS_PR_UnreliableUnordered;

    uint32_t offset = 0;
    for (uint8_t i = 0; i < (uint8_t)total_chunks; i++) {
        uint32_t chunk_len = size - offset;
        if (chunk_len > MAX_CHUNK_PAYLOAD) chunk_len = MAX_CHUNK_PAYLOAD;

        pkt_buf[5] = i;
        memcpy(&pkt_buf[7], data + offset, chunk_len);

        opts.DataLengthBytes = 7 + chunk_len;
        opts.Data            = pkt_buf;
        EOS_P2P_SendPacket(g_p2p, &opts);

        offset += chunk_len;
    }
    return (int)size;
}

int eos_recv_packet(uint8_t channel, void* out_buf, uint32_t max_buf_size,
                    uint32_t* out_bytes_read, char* out_sender_puid) {
    if (!g_local_puid) return -1;

    EOS_P2P_ReceivePacketOptions opts = {0};
    opts.ApiVersion       = EOS_P2P_RECEIVEPACKET_API_LATEST;
    opts.LocalUserId      = g_local_puid;
    opts.MaxDataSizeBytes = max_buf_size;
    opts.RequestedChannel = &channel;

    EOS_ProductUserId sender;
    EOS_P2P_SocketId socket_id;
    uint8_t out_channel;

    EOS_EResult res = EOS_P2P_ReceivePacket(
        g_p2p, &opts, &sender, &socket_id, &out_channel, out_buf, out_bytes_read
    );
    if (res == EOS_Success && out_sender_puid) {
        int32_t len = EOS_PRODUCTUSERID_MAX_LENGTH + 1;
        EOS_ProductUserId_ToString(sender, out_sender_puid, &len);
    }
    return (res == EOS_Success) ? 0 : -1;
}

void eos_shutdown(void) {
    if (g_platform) EOS_Platform_Release(g_platform);
    EOS_Shutdown();
}