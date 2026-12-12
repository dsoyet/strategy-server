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
  slots = [ "strategy-a" "strategy-b" ];
  queue = "/run/strategy-control";
in {
  users.groups.strategy-view = {};
  users.groups.strategy-web = {};
  users.users = lib.genAttrs slots (_: {
    isSystemUser = true;
    group = "strategy-view";
  }) // {
    strategy-web = {
      isSystemUser = true;
      group = "strategy-web";
      extraGroups = [ "strategy-view" ];
    };
  };
  systemd.tmpfiles.rules = [
    "d ${queue} 0700 strategy-web strategy-web -"
    "d /etc/strategy 0755 root root -"
  ];
  systemd.paths.strategy-control = {
    wantedBy = [ "multi-user.target" ];
    pathConfig.PathExists = [ "${queue}/start-a" "${queue}/start-b" "${queue}/stop-a" "${queue}/stop-b" ];
  };
  systemd.services = lib.genAttrs slots (name: let slot = lib.removePrefix "strategy-" name; in {
    restartIfChanged = false;
    stopIfChanged = false;
    unitConfig.ConditionPathExists = "/etc/strategy/${slot}/watch.py";
    environment = environment // { RPC_HOST = rpcHost; HOME = "/var/lib/${name}"; };
    serviceConfig = common // {
      User = name;
      InaccessiblePaths = [ ("-/var/lib/strategy-" + (if slot == "a" then "b" else "a")) ];
      StateDirectory = name;
      StateDirectoryMode = "0750";
      WorkingDirectory = "/var/lib/${name}";
      ExecStart = "${py} -B -P -u -m production.runner ${slot}";
      TimeoutStopSec = 55;
      Restart = "no";
      IPAddressDeny = "any";
      IPAddressAllow = rpcHost;
      MemoryMax = "640M";
    };
  }) // {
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
        ExecStart = "${py} -B -P -u -m uvicorn production.server:app --host 127.0.0.1 --port 18876 --no-access-log --no-proxy-headers";
        Restart = "on-failure";
      };
    };
    strategy-control = {
      serviceConfig.Type = "oneshot";
      script = ''
        for slot in a b; do
          for op in start stop; do
            file="${queue}/$op-$slot"
            if test -f "$file"; then
              ${pkgs.systemd}/bin/systemctl "$op" "strategy-$slot.service" || true
              rm -f -- "$file"
            fi
          done
        done
      '';
    };
  };
  services.caddy.virtualHosts.${site}.extraConfig = lib.mkBefore (builtins.readFile ./route.caddy);
}
