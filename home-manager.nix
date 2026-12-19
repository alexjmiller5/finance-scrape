{ config, lib, pkgs, ... }:

let
  cfg = config.programs.finance-scrape;
  toml = pkgs.formats.toml { };
in {
  options.programs.finance-scrape = {
    enable = lib.mkEnableOption "finance-scrape";
    package = lib.mkOption {
      type = lib.types.package;
      default = pkgs.callPackage ./package.nix { };
      description = "finance-scrape package to install.";
    };
    settings = lib.mkOption {
      type = toml.type;
      default = { };
      description = "Written to finance-scrape/config.toml. Never put secrets here: the Nix store is readable by everyone.";
    };
  };

  config = lib.mkIf cfg.enable {
    home.packages = [ cfg.package ];
    xdg.configFile."finance-scrape/config.toml" = lib.mkIf (cfg.settings != { }) {
      source = toml.generate "finance-scrape-config.toml" cfg.settings;
    };
  };
}
