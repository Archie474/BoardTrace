declare module "virtual:boardtrace-validators" {
  const validators: Record<string, (data: unknown) => boolean>;
  export default validators;
}
