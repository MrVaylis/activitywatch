fn main() -> Result<(), Box<dyn std::error::Error>> {
    let catalog = aw_contracts::schema_catalog()?;
    let mut args = std::env::args_os().skip(1);
    match (args.next(), args.next(), args.next()) {
        (None, None, None) => println!("{}", serde_json::to_string_pretty(&catalog)?),
        (Some(command), Some(path), None) if command == "--write" => {
            let text = serde_json::to_string_pretty(&catalog)? + "\n";
            std::fs::write(path, text)?;
        }
        (Some(command), Some(path), None) if command == "--check" => {
            let existing: serde_json::Value = serde_json::from_slice(&std::fs::read(path)?)?;
            if existing != catalog {
                return Err("contract schema catalog drift; regenerate the catalog".into());
            }
        }
        _ => return Err("usage: export-contracts [--write PATH | --check PATH]".into()),
    }
    Ok(())
}
