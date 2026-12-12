{ revision, depId, site, issuer, gateway, rpcHost }:
{ config, lib, pkgs, ... }:
let
  release = "/var/lib/strategy-releases/${revision}";
  py = "${pkgs.python313}/bin/python3.13";
  environment = {
    PYTHONPATH = "${release}:/var/lib/strategy-deps/${depId}";
    LD_LIBRARY_PATH = lib.makeLibraryPath [ pkgs.stdenv.cc.cc.lib pkgs.zlib ];
    REVISION = revision;
    GATE = gateway;
    OPENBLAS_NUM_THREADS = "1";
  };
  common = {
    ProtectSystem = "strict";
    ProtectHome = true;
    PrivateTmp = true;
    NoNewPrivileges = true;
    PrivateDevices = true;
    ProtectProc = "invisible";
    CapabilityBoundingSet = "";
    RestrictSUIDSGID = true;
    RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_UNIX" ];
    LimitCORE = 0;
    UMask = "0027";
  };
  admin = pkgs.writeShellScript "strategy-admin" ''
    export GATE=${lib.escapeShellArg gateway}
    exec ${py} -I -B ${release}/production/admin.py "$@"
  '';
  remote = rpcHost != "127.0.0.1";
  identity = "/var/lib/strategy-identity/current";
  queue = "/run/strategy-control";
in {
  users.groups.strategy-channel = {};
  users.users.strategy-identity = lib.mkIf (!remote) {
    isSystemUser = true;
    group = "strategy-channel";
  };
  users.groups.strategy-view = {};
  users.groups.strategy-web = {};
  environment.etc."strategy-admin".source = admin;
  users.users = {
    strategy-discovery = {
      isSystemUser = true;
      group = "strategy-view";
    };
    strategy-web = {
      isSystemUser = true;
      group = "strategy-web";
      extraGroups = [ "strategy-view" ];
    };
  };
  systemd.tmpfiles.rules = [
    "d ${queue} 0750 root strategy-web -"
    "d ${queue}/stage 0700 strategy-web strategy-web -"
    "d ${queue}/inbox 0700 strategy-web strategy-web -"
    "d /etc/strategy 0755 root root -"
    "d /run/strategy-start 0700 root root -"
    "d /var/lib/private/strategy-runs 0755 root root -"
  ];
  systemd.paths.strategy-control = {
    wantedBy = [ "multi-user.target" ];
    pathConfig.DirectoryNotEmpty = "${queue}/inbox";
  };
  systemd.timers.strategy-catalog = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnBootSec = "10s"; OnUnitActiveSec = "3min"; AccuracySec = "5s"; };
  };
  systemd.timers.strategy-peer = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnBootSec = "1min"; OnUnitActiveSec = "5min"; AccuracySec = "10s"; };
  };
  systemd.services = {
    strategy-identity = lib.mkIf (!remote) {
      wantedBy = [ "multi-user.target" ];
      after = [ "trading-server.service" ];
      environment = environment // { RPC_HOST = rpcHost; };
      serviceConfig = common // {
        User = "strategy-identity";
        Group = "strategy-channel";
        RuntimeDirectory = "strategy-identity";
        RuntimeDirectoryMode = "0750";
        WorkingDirectory = "/run/strategy-identity";
        ExecStart = "${py} -P -B -u -m production.identity serve";
        Restart = "always";
        RestartSec = 10;
        IPAddressDeny = "any";
        IPAddressAllow = rpcHost;
      };
    };
    strategy-peer = {
      after = lib.optional (!remote) "strategy-identity.service";
      environment = environment // { RPC_HOST = rpcHost; };
      serviceConfig = common // {
        Type = "oneshot";
        User = "ss-channel_probe";
        DynamicUser = true;
        Group = "strategy-channel";
        LoadCredential = lib.optionals remote (map (name: "${name}:${identity}/${name}") [ "authority.crt" "leaf.crt" "identity.key" ]);
        ExecStart = "${py} -P -B -u -m production.identity probe";
        TimeoutStartSec = 40;
        IPAddressDeny = "any";
        IPAddressAllow = rpcHost;
      };
    };
    strategy-catalog = {
      environment = environment // { RPC_HOST = rpcHost; };
      serviceConfig = common // {
        Type = "oneshot";
        User = "strategy-discovery";
        Group = "strategy-view";
        RuntimeDirectory = "strategy-discovery";
        RuntimeDirectoryMode = "0750";
        RuntimeDirectoryPreserve = "yes";
        WorkingDirectory = "/run/strategy-discovery";
        ExecStart = "${py} -B -P -u -m production.catalog";
        TimeoutStartSec = 50;
        IPAddressDeny = "any";
        IPAddressAllow = rpcHost;
      };
    };
    "strategy-run@" = {
      restartIfChanged = false;
      stopIfChanged = false;
      unitConfig.ConditionPathExists = "/etc/strategy/%i/program.py";
      environment = environment // { RPC_HOST = rpcHost; HOME = "/var/lib/strategy-runs/%i"; };
      serviceConfig = common // {
        DynamicUser = true;
        User = "ss-%i";
        Group = "strategy-view";
        EnvironmentFile = "-/run/strategy-start/%i";
        StateDirectory = "strategy-runs/%i";
        StateDirectoryMode = "0711";
        WorkingDirectory = "/var/lib/strategy-runs/%i";
        ExecStart = "${py} -B -P -u -m production.runner %i";
        # Let the trusted parent wake the child through its JSON pipe first.
        KillMode = "mixed";
        TimeoutStopSec = 55;
        Restart = "no";
        IPAddressDeny = "any";
        IPAddressAllow = rpcHost;
        MemoryMax = "640M";
        TasksMax = 64;
        CPUQuota = "100%";
      };
    };
    strategy-web = {
      wantedBy = [ "multi-user.target" ];
      path = [ pkgs.systemd ];
      environment = environment // { SITE = site; ISSUER = issuer; };
      serviceConfig = common // {
        User = "strategy-web";
        StateDirectory = "strategy-web";
        StateDirectoryMode = "0700";
        WorkingDirectory = "/var/lib/strategy-web";
        ReadWritePaths = [ queue ];
        BindReadOnlyPaths = [ "/var/lib/private/strategy-runs:/run/strategy-views" ];
        ExecStart = "${py} -B -P -u -m uvicorn production.server:app --host 127.0.0.1 --port 18876 --no-access-log --no-proxy-headers";
        Restart = "on-failure";
      };
    };
    strategy-control = {
      serviceConfig.Type = "oneshot";
      serviceConfig.ExecStart = "${admin} drain";
    };
  };
  services.caddy.virtualHosts.${site}.extraConfig = lib.mkBefore (builtins.readFile ./route.caddy);
}
